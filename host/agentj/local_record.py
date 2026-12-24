"""Fresh owner-approved private records. No installed-code mutation or repair claim."""
from __future__ import annotations
import asyncio
import contextlib
import copy
import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shlex
import stat
import sys
import time

from . import local_patches

TOOL='agentj local record'
INSTALL_ROOT=Path(__file__).resolve().parents[1]
LIMIT=256*1024
MAX_FILES=20
DIR=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
HEX=re.compile(r'[0-9a-f]{64}\Z')

class Refused(ValueError):
    """str() is the stable code; message, when present, is one plain sentence for the owner."""
    def __init__(self,code,message=None):super().__init__(code);self.message=message

DAMAGED=('没有登记，也没有改动任何东西：清单 ~/.agentj-local/MANIFEST.json 读不出来或格式不对；请先把它备份到别处，修好或换回完好的一份，再重新登记。 / '
         'Nothing was recorded or changed: ~/.agentj-local/MANIFEST.json is unreadable or malformed; back it up elsewhere, repair it or put back a good copy, then record again.')

def encode(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()

def sha(value):return hashlib.sha256(value).hexdigest()

def strings(value):
    if isinstance(value,str):yield value
    elif isinstance(value,dict):
        for k,v in value.items():yield from strings(k);yield from strings(v)
    elif isinstance(value,list):
        for v in value:yield from strings(v)

def relative(value):
    if (not isinstance(value,str) or not local_patches._target(value) or not value
            or str(PurePosixPath(value))!=value or len(value)>240 or not all(c.isprintable() for c in value)):raise Refused('unsafe_relative_target')
    return value

def absolute(value):
    if (not isinstance(value,str) or not value.startswith('/') or str(Path(value))!=value
            or '..' in Path(value).parts or not all(c.isprintable() for c in value) or len(value)>4096):raise Refused('unsafe_root')
    return Path(value)

def locate(refused,info,path,fix=None):
    """Say which folder or file was refused and the one command that settles it. The rule itself is unchanged."""
    path=str(path);mine=info.st_uid==os.getuid()
    refused.details={'path':path,'mode':format(stat.S_IMODE(info.st_mode),'04o')}
    if not mine:
        refused.details['help']='This belongs to another account; nothing was changed. Use a copy that your own account owns, then retry. / 它属于别的账户，没有改动任何东西。请换成你自己账户名下的一份，然后重试。'
    elif fix:
        refused.details.update(fix=fix,help='Other accounts can change or read this (some systems create folders that way by default); nothing was changed. Run the fix command, then retry. / 别的账户能改动或读取它（有些系统新建文件夹默认就是这样），没有改动任何东西。请执行 fix 里的命令，然后重试。')
    return refused

def closing(path,private=False,tree=False):
    """The command that removes other accounts' access; `tree` when everything below is read as well."""
    return 'chmod '+('-R ' if tree else '')+('go-rwx' if private else 'go-w')+' -- '+shlex.quote(str(path))

def where(fd):
    """The absolute path of an open folder, None when the system does not tell (no /proc)."""
    try:path=os.readlink('/proc/self/fd/'+str(fd))
    except OSError:return None
    return path if path.startswith('/') and not path.endswith(' (deleted)') else None

def locate_in(refused,info,fd,name=''):
    """locate() for something inside an open folder. A command is only named with an absolute path: a relative one would
    change whatever folder the owner happens to be in."""
    root=where(fd)
    if root is None:return locate(refused,info,name or 'source folder / 来源文件夹')
    return locate(refused,info,root+('/'+name if name else ''),closing(root,tree=True) if info.st_mode&0o022 else None)

def directory(path, private=False, tree=False):
    """Walk every absolute component, not just its leaf, without following links."""
    path=absolute(str(path));fd=os.open('/',DIR)
    try:
        for part in path.parts[1:]:
            nxt=os.open(part,DIR,dir_fd=fd);os.close(fd);fd=nxt
        info=os.fstat(fd)
        if info.st_uid!=os.getuid() or info.st_mode&0o022 or private and info.st_mode&0o077:
            raise locate(Refused('unsafe_directory'),info,path,closing(path,private,tree))
        return fd
    except BaseException:
        os.close(fd);raise

def ident(fd):
    s=os.fstat(fd);return [s.st_dev,s.st_ino]

def current(path,fd):
    try:
        now=directory(path)
        try:return ident(now)==ident(fd)
        finally:os.close(now)
    except (OSError,Refused):return False

def read(fd,path):
    parts=relative(path).split('/');parent=os.dup(fd)
    try:
        for part in parts[:-1]:
            nxt=os.open(part,DIR,dir_fd=parent);os.close(parent);parent=nxt
        f=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        try:
            before=os.fstat(f)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or before.st_nlink!=1
                    or before.st_size>LIMIT or before.st_mode&0o022):
                raise locate_in(Refused('unsafe_file'),before,fd,path)
            raw=b''
            while len(raw)<=LIMIT:
                chunk=os.read(f,LIMIT+1-len(raw))
                if not chunk:break
                raw+=chunk
            after=os.fstat(f);named=os.stat(parts[-1],dir_fd=parent,follow_symlinks=False)
            if len(raw)>LIMIT or any(getattr(before,k)!=getattr(after,k) for k in ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns','st_mode','st_nlink')) or (named.st_dev,named.st_ino)!=(after.st_dev,after.st_ino):raise Refused('source_changed')
            raw.decode('utf-8')
            if b'\x00' in raw:raise Refused('binary_refused')
            return raw
        finally:os.close(f)
    finally:os.close(parent)

def scan(work,values):
    from . import peer_guard
    index=peer_guard.SecretIndex.build(workdir=work,fragment_size=8);index.require_complete()
    for value in values:
        text=value.decode('utf-8') if isinstance(value,bytes) else value
        if not peer_guard.outbound(text,index).ok:raise Refused('secret_refused')
    index.require_complete()

def inventory(fd,prefix='',max_files=MAX_FILES):
    out={}
    os.lseek(fd,0,os.SEEK_SET)  # btrfs lists a held folder as it was when opened, until it is rewound
    for name in sorted(os.listdir(fd)):
        path=relative(prefix+name);info=os.stat(name,dir_fd=fd,follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            child=os.open(name,DIR,dir_fd=fd)
            try:out.update(inventory(child,path+'/',max_files))
            finally:os.close(child)
        elif stat.S_ISREG(info.st_mode):out[path]=read(fd,name)
        else:raise Refused('unsafe_feature')
        if len(out)>max_files or sum(map(len,out.values()))>LIMIT:raise Refused('inventory_too_large')
    return out

def prepare(value,work):
    if not isinstance(value,dict) or len(encode(value))>16000:raise Refused('invalid_contract')
    value=copy.deepcopy(value);kind=value.get('kind')
    common={'kind','description','validation','rollback'}
    typed=kind=='feature' and 'entry_kind' in value
    wanted=common|({'baseline_root','baseline_sha256','files','father_ticket'} if kind=='patch' else
                   {'source','entry_kind','harness','skill_name'} if typed else {'source','entry'} if kind=='feature' else set())
    if kind not in ('patch','feature') or set(value)!=wanted:raise Refused('invalid_contract')
    for key in ('description','validation','rollback'):
        if not isinstance(value[key],str) or not value[key].strip() or len(value[key])>1000:raise Refused('invalid_description')
    install=absolute(str(INSTALL_ROOT));installed=directory(install,tree=True)
    try:
        record={'kind':kind,'install_root':str(install),'install_identity':ident(installed)}
        payload={}
        if kind=='patch':
            files=value['files'];proof=value['baseline_sha256'];ticket=value['father_ticket']
            if (not isinstance(files,list) or not 1<=len(files)<=MAX_FILES or len(set(files))!=len(files)
                    or not isinstance(proof,dict) or set(proof)!=set(files) or not isinstance(ticket,str)
                    or not re.fullmatch(r'[A-Za-z0-9-]{1,80}',ticket)):raise Refused('invalid_patch_contract')
            baseline=absolute(value['baseline_root']);base=directory(baseline,tree=True)
            try:
                record.update(files=files,baseline_identity=ident(base),baseline_origin='owner_local_sha256')
                old,new={},{}
                for path in files:
                    relative(path)
                    if not isinstance(proof[path],str) or not HEX.fullmatch(proof[path]):raise Refused('invalid_baseline_hash')
                    old[path]=read(base,path);new[path]=read(installed,path)
                    if sha(old[path])!=proof[path]:raise Refused('baseline_hash_mismatch')
                if sum(map(len,old.values()))+sum(map(len,new.values()))>LIMIT:raise Refused('inventory_too_large')
                diff=''.join(''.join(difflib.unified_diff(old[p].decode().splitlines(True),new[p].decode().splitlines(True),fromfile='a/'+p,tofile='b/'+p)) for p in files).encode()
                if not diff:raise Refused('no_changes')
                # Keep final-line semantics unambiguous; later apply must not guess them.
                if any(raw and not raw.endswith(b'\n') for raw in (*old.values(),*new.values())):raise Refused('newline_required')
                payload={'fix.patch':diff,**{'base/'+p:raw for p,raw in old.items()}}
                record.update(baseline_sha256={p:sha(raw) for p,raw in old.items()},target_sha256={p:sha(raw) for p,raw in new.items()},father_ticket=ticket)
                if not current(baseline,base):raise Refused('source_changed')
            finally:os.close(base)
        else:
            source=absolute(value['source'])
            if typed:
                from . import local_relink
                mapped=local_relink.mapping(value);entry=None
            else:entry=relative(value['entry'])
            if source==install or install in source.parents:raise Refused('feature_inside_installation')
            fd=directory(source,tree=True)
            try:
                files=inventory(fd)
                if not files:raise Refused('empty_feature')
                record.update(path=str(source),entry=mapped['entry'] if typed else str(install/entry),source_identity=ident(fd),source_sha256={p:sha(raw) for p,raw in files.items()})
                if typed:
                    record.update(mapped)
                    record['source_facts']=local_relink.facts(fd)
                    verified,source_identity,source_files=local_relink.source(record)
                    if source_identity!=ident(fd) or source_files!=files:raise Refused('source_changed')
                if not current(source,fd):raise Refused('source_changed')
            finally:os.close(fd)
            scan(work,[*files.keys(),*files.values()])
        if not current(install,installed):raise Refused('source_changed')
        from . import __version__
        record['runtime_version']=__version__
        payload['README.md']=('Local record, not official repair proof / 本地记录，不是官方修复证明\n\n'+''.join(k+': '+value[k]+'\n' for k in ('description','validation','rollback'))).encode()
        scan(work,[*strings(value),*strings(record),*payload.keys(),*payload.values()])
        if sum(map(len,payload.values()))+len(encode(record))>LIMIT-1024:raise Refused('inventory_too_large')
        record['payload_sha256']={p:sha(raw) for p,raw in payload.items()}
        return record,payload
    finally:os.close(installed)

def manifest_fault(fd,code):
    """Only explains a refusal read() already made: which file, why, and what the owner can do next."""
    def text(zh,zh_next,en,en_next):
        return (f'没有登记，也没有改动任何东西：清单 ~/.agentj-local/MANIFEST.json {zh}；请{zh_next}，再重新登记。 / '
                f'Nothing was recorded or changed: ~/.agentj-local/MANIFEST.json {en}; {en_next}, then record again.')
    if code=='binary_refused':
        return text('里面有空字节，可能已经损坏','先把它备份到别处，修好或换回完好的一份','contains null bytes and may be damaged','back it up elsewhere, repair it or put back a good copy')
    try:row=os.stat('MANIFEST.json',dir_fd=fd,follow_symlinks=False)
    except OSError:return DAMAGED
    if not stat.S_ISREG(row.st_mode):
        return text('不是普通文件（例如是软链）','先把它备份到别处，看看它指向哪里，再换成一份独立的普通文件','is not a regular file (for example a link)','back it up elsewhere, see where it points and replace it with a separate regular file')
    if row.st_uid!=os.getuid():
        return text('不属于当前用户','先弄清是谁写的，确认内容后换成当前用户自己的一份','does not belong to the current user','find out who wrote it, check its content and replace it with your own copy')
    if row.st_nlink!=1:
        return text(f'有 {row.st_nlink} 个硬链接，别处改动会直接改到它','先弄清另一个名字是谁建的，确认内容后换成一份独立的副本',f'has {row.st_nlink} hard links, so a change elsewhere changes it too','find out who made the other name, check the content and replace it with a separate copy')
    if row.st_mode&0o022:
        return text(f'的权限是 {row.st_mode&0o7777:04o}，其他用户也能改它','先确认内容没被别人改过，再运行 chmod 600 ~/.agentj-local/MANIFEST.json',f'has mode {row.st_mode&0o7777:04o}, so other users can change it','check that nobody changed its content and run chmod 600 ~/.agentj-local/MANIFEST.json')
    if row.st_size>LIMIT:
        return text(f'超过 {LIMIT//1024} KB 上限','先把它备份到别处，看看里面多了什么，修好或换回完好的一份',f'is over the {LIMIT//1024} KB limit','back it up elsewhere, see what was added, repair it or put back a good copy')
    return DAMAGED

def manifest(fd):
    try:raw=read(fd,'MANIFEST.json')
    except FileNotFoundError:return None,{'schema':1,'patches':[],'features':[]}
    except Refused as exc:
        if str(exc) not in ('unsafe_file','binary_refused'):raise
        told=Refused(str(exc),manifest_fault(fd,str(exc)));told.details=getattr(exc,'details',{})   # locate(): path, mode, fix
        raise told from None
    except (OSError,UnicodeError):raise Refused('invalid_manifest',manifest_fault(fd,'invalid_manifest')) from None
    try:value=json.loads(raw)
    except (ValueError,RecursionError):raise Refused('invalid_manifest',DAMAGED) from None
    if (not isinstance(value,dict) or set(value)!={'schema','patches','features'} or value.get('schema')!=1
            or any(not isinstance(value.get(k),list) for k in ('patches','features'))):raise Refused('invalid_manifest',DAMAGED)
    for kind in ('patches','features'):
        ids=set()
        for row in value[kind]:
            if (not isinstance(row,dict) or not local_patches.IDENT.fullmatch(str(row.get('id','')))
                    or not row['id'].startswith('p' if kind=='patches' else 'f') or row['id'] in ids):raise Refused('invalid_manifest',DAMAGED)
            ids.add(row['id'])
    for kind in ('patches','features'):
        if len(value[kind])>=100:
            raise Refused('manifest_full',f'没有登记，也没有改动任何东西：清单 ~/.agentj-local/MANIFEST.json 没有损坏，但 {kind} 里已有 {len(value[kind])} 条，到了 100 条上限；'
                f'请先备份清单，从里面去掉不再需要的条目，并把 ~/.agentj-local/{kind} 下对应编号的目录移到 ~/.agentj-local 以外的地方保存，再重新登记。 / '
                f'Nothing was recorded or changed: ~/.agentj-local/MANIFEST.json is not damaged, but {kind} already holds {len(value[kind])} entries and the limit is 100; '
                f'back up the manifest, take out entries you no longer need, move their numbered folders under ~/.agentj-local/{kind} to a place outside ~/.agentj-local, then record again.')
    return raw,value

def workspace_snapshot():
    home=Path.home();hfd=directory(home)
    try:
        try:fd=os.open('.agentj-local',DIR,dir_fd=hfd)
        except FileNotFoundError:return None,None
        try:
            info=os.fstat(fd)
            if info.st_uid!=os.getuid() or info.st_mode&0o077:raise locate(Refused('unsafe_workspace'),info,home/'.agentj-local',closing(home/'.agentj-local',True))
            raw,_=manifest(fd);return ident(fd),sha(raw or b'')
        finally:os.close(fd)
    finally:os.close(hfd)

def write(fd,path,raw):
    parts=relative(path).split('/');parent=os.dup(fd)
    try:
        for part in parts[:-1]:
            try:os.mkdir(part,0o700,dir_fd=parent)
            except FileExistsError:pass
            nxt=os.open(part,DIR,dir_fd=parent);os.close(parent);parent=nxt
        leaf=os.open(parts[-1],os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=parent)
        try:
            with os.fdopen(leaf,'wb',closefd=False) as stream:stream.write(raw);stream.flush();os.fsync(leaf)
            written_identity=ident(leaf)
        finally:os.close(leaf)
        os.fsync(parent)
        return written_identity
    finally:os.close(parent)

def named_identity(fd,name):
    row=os.stat(name,dir_fd=fd,follow_symlinks=False)
    return [row.st_dev,row.st_ino]

def folders(fd,prefix=''):
    """Every private subfolder; inventory() lists files only, and an extra empty folder is unknown data too."""
    info=os.fstat(fd)
    if info.st_uid!=os.getuid() or info.st_mode&0o077:raise Refused('unsafe_feature')
    out={prefix}
    for name in os.listdir(fd):
        if stat.S_ISDIR(os.stat(name,dir_fd=fd,follow_symlinks=False).st_mode):
            child=os.open(name,DIR,dir_fd=fd)
            try:out|=folders(child,prefix+name+'/')
            finally:os.close(child)
    return out

def published(root,kind,name,held,content):
    """The record folder under its public name is still the held object with exactly these bytes."""
    parent=os.open(kind,DIR,dir_fd=root)
    try:
        verify=os.open(name,DIR,dir_fd=parent)
        try:return ident(verify)==ident(held) and inventory(verify,max_files=MAX_FILES+3)==content
        finally:os.close(verify)
    finally:os.close(parent)

def leftover(root,kind,name,content):
    """An interrupted record occupies this number without a manifest row. Return it held open when it is byte for byte
    what this approval records, None when the number is free; refuse and touch nothing in every other case."""
    where='~/.agentj-local/'+kind;held=None
    def refuse(zh,en):
        return Refused('record_leftover_conflict',f'没有登记，也没有改动任何东西：{where} 被占用但不在清单里，{zh}；请先打开看看，确认后把它整个移到 ~/.agentj-local 以外的地方保存，再重新登记。 / '
            f'Nothing was recorded or changed: {where} is occupied but not in the manifest, and {en}; inspect it, move it whole to a place outside ~/.agentj-local, then record again.')
    try:
        try:parent=os.open(kind,DIR,dir_fd=root)
        except FileNotFoundError:return None
        where+='/'+name
        try:
            try:held=os.open(name,DIR,dir_fd=parent)
            except FileNotFoundError:return None
        finally:os.close(parent)
        found=inventory(held,max_files=MAX_FILES+3)
        wanted={''}|{str(p)+'/' for path in content for p in PurePosixPath(path).parents if str(p)!='.'}
        same_folders=folders(held)==wanted
        if found==content and same_folders:
            keep,held=held,None;return keep
    except (OSError,ValueError):raise refuse('而且它不是一个可以安全核对的普通目录（例如是软链、文件，或里面有链接）','it is not a plain folder that can be checked safely (for example a link, a file, or links inside)') from None
    finally:
        if held is not None:os.close(held)
    if same_folders and older(found,content):raise refuse('登记的内容相同，但它是在另一个 Agent J 版本或安装目录下写的','it holds the same item but was written by another Agent J version or installation folder')
    raise refuse('内容和这次要登记的不一样','its content differs from what you are recording now')

def older(found,content):
    """Only explains a refusal: the same item, recorded by another Agent J version or installation folder."""
    rest=lambda files:{p:raw for p,raw in files.items() if p!='record.json'}
    item=lambda raw:{k:v for k,v in json.loads(raw).items() if k not in ('runtime_version','install_root','install_identity')}
    try:return rest(found)==rest(content) and item(found['record.json'])==item(content['record.json'])
    except (KeyError,ValueError,AttributeError,RecursionError):return False

def renameat2(afd,a,bfd,b,flags):
    import ctypes
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint];fn.restype=ctypes.c_int
    return fn(afd,os.fsencode(a),bfd,os.fsencode(b),flags)==0

def exchange(fd,a,b):
    if not renameat2(fd,a,fd,b,2):raise Refused('manifest_exchange_unavailable')

def put_back(backups,saved,parent,name):
    """What was moved turned out not to be what was checked. Back to its own name if that is free (never replacing), else
    it stays whole in the backups. True: back."""
    back=renameat2(backups,saved,parent,name,1)
    with contextlib.suppress(OSError):os.fsync(parent);os.fsync(backups)
    return back

BACKUPS='record-backups'
# Facts of the moment a record was written (an upgrade or an edited source changes them), not of what was asked.
MOMENT={'install_root','install_identity','runtime_version','baseline_identity','source_identity','source_sha256','source_facts'}

class Kept(Refused):
    """A leftover that is not provably a bare placeholder: nothing is moved, the owner is told where it is and what to do."""
    def __init__(self,path,reason):
        super().__init__('record_residue_kept')
        self.details={'residue':str(path),'reason':reason,'help':'An unregistered folder with data this request would not write again is in the way; nothing was changed. If an earlier record was interrupted, run that same record once more first. Otherwise look inside, move the folder to a place of your own (do not delete it), then retry. / 有一个没登记的文件夹挡住了位置，里面的内容不是本次请求会重新写出的，因此没有动它。如果是之前登记中断留下的，请先用当时同样的内容再登记一次；否则请先查看，再把它移到你自己的位置（不要删除），然后重试。'}

def asked(record):
    out={k:v for k,v in record.items() if k not in MOMENT}
    if 'entry_kind' not in record and 'entry' in record:out['entry']=os.path.relpath(record['entry'],record['install_root'])
    return out

def reached_manifest(root,kind,name):
    """Which of the two rules a folder without a manifest row falls under. True: a private '.manifest-…' beside the manifest
    lists this very number, so an attempt had already written its manifest and then reported record_recovery_required (or the
    row was lost later), or the folder is empty: residue() moves it to the backups. False: it was cut off before that, and
    leftover() completes it in place or refuses."""
    try:
        parent=os.open(kind,DIR,dir_fd=root)
        try:
            slot=os.open(name,DIR,dir_fd=parent)
            try:
                if not os.listdir(slot):return True
            finally:os.close(slot)
        finally:os.close(parent)
    except OSError:pass
    for other in os.listdir(root):
        if not re.fullmatch(r'\.manifest-[0-9a-f]{24}',other):continue
        try:rows=json.loads(read(root,other))[kind]
        except (OSError,ValueError,TypeError,KeyError,RecursionError):continue
        if isinstance(rows,list) and any(isinstance(row,dict) and row.get('id')==name for row in rows):return True
    return False

def residue(root,path,kind,name,used,record,payload):
    """Identity of a bare placeholder at an unregistered slot, None when the slot is free, Kept for anything else.
    Bare = no file at all, or exactly the files this same request writes again. The caller holds the workspace
    lock, so a slot seen here never belongs to an operation still running."""
    try:parent=os.open(kind,DIR,dir_fd=root)
    except FileNotFoundError:return None
    try:
        names=os.listdir(parent)
        if name not in names:return None
        where=path/kind/name;number=int(name[1:])
        # Slots fill in order, so any later one means this slot was registered before the manifest lost it.
        if any(int(i[1:])>number for i in (*used,*(n for n in names if local_patches.IDENT.fullmatch(n)))):raise Kept(where,'manifest_mismatch')
        try:
            fd=os.open(name,DIR,dir_fd=parent)
            try:
                seen=ident(fd);found=inventory(fd,max_files=MAX_FILES+3)
                if not found:return seen
                raw=found.pop('record.json',b'null');old=json.loads(raw)
                if (found==payload and isinstance(old,dict) and raw==encode(old)+b'\n' and asked(old)==asked(record)):return seen
            finally:os.close(fd)
        except (OSError,ValueError,TypeError,KeyError,RecursionError):raise Kept(where,'unreadable_content') from None
        raise Kept(where,'different_content')
    finally:os.close(parent)

def set_aside(st,root,kind,name,seen):
    """Move a bare placeholder to the backup folder. One rename: a power cut leaves it whole, here or there."""
    from . import bounded_plan
    try:os.mkdir(BACKUPS,0o700,dir_fd=root)
    except FileExistsError:pass
    backups=os.open(BACKUPS,DIR,dir_fd=root)
    try:
        parent=os.open(kind,DIR,dir_fd=root)
        try:
            # Letters only: the log redacts digit runs as phone numbers, and this name has to stay findable there.
            os.fsync(root);saved=name+'-'+''.join(secrets.choice('abcdefghijklmnop') for _ in range(24))
            bounded_plan._rename_exclusive(parent,name,backups,saved)
            os.fsync(backups);os.fsync(parent)
            if named_identity(backups,saved)!=seen:
                back=put_back(backups,saved,parent,name)
                raise Kept(Path.home()/'.agentj-local'/(kind if back else BACKUPS)/(name if back else saved),'changed_while_moving')
        finally:os.close(parent)
    finally:os.close(backups)
    st.log('local_record_residue_moved',id=name,name=BACKUPS+'/'+saved)

def backups_of(root,path,name):
    """Read from disk, so that a retry after a power cut still reports what an earlier attempt moved."""
    try:fd=os.open(BACKUPS,DIR,dir_fd=root)
    except OSError:return []
    try:return [str(path/BACKUPS/n) for n in sorted(os.listdir(fd)) if re.fullmatch(re.escape(name)+'-[a-p]{24}',n)]
    finally:os.close(fd)

KEPT_HELP='This record is saved. The folders in residue_kept were not touched: they hold something this program cannot prove it wrote, or another record is running. With changed_while_moving another program replaced the folder during the move: it is whole, at the path shown. They block nothing; look inside before you move them. / 本次登记已保存。residue_kept 里的文件夹没有动：里面有本程序不能证明是自己写的内容，或者另一个登记正在进行。原因是 changed_while_moving 的，是移动时被别的程序换过，内容完整，就在所写的位置。它们不影响使用；移动前请先查看。'
RECENT=3600   # no record runs this long
ENTRIES=50000   # how much of the known state folders is searched for a lock before it counts as unknown
STAGE=re.compile(r'\.record-[0-9a-f]{24}\Z')
# Everything prepare() and commit() may put into record.json.
NEEDED={'id','status','kind','install_root','install_identity','runtime_version','payload_sha256'}
WRITTEN=NEEDED|MOMENT|{'files','baseline_origin','baseline_sha256','target_sha256','father_ticket','patch','path','entry','entry_schema','entry_kind','harness','skill_name'}

def staged(root,name,content):
    """Identity of a hidden staging folder that provably holds only what this program wrote, else a Refused reason.
    Complete: record.json as this program writes it, naming exactly the files beside it by hash. Cut short: nothing
    but whole or torn copies of files the request that just succeeded has written again."""
    try:
        fd=os.open(name,DIR,dir_fd=root)
        try:
            info=os.fstat(fd)
            if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:raise Refused('different_content')
            found=inventory(fd,max_files=MAX_FILES+3);raw=found.pop('record.json',None)
            if raw is None:ours=all(body==content.get(path,b'')[:len(body)] and path in content for path,body in found.items())
            else:
                old=json.loads(raw)
                ours=(isinstance(old,dict) and NEEDED<=set(old)<=WRITTEN and raw==encode(old)+b'\n' and old['status']=='pending_review'
                      and local_patches.IDENT.fullmatch(str(old['id'])) and old['payload_sha256']=={path:sha(body) for path,body in found.items()})
            if not ours:raise Refused('different_content')
            return ident(fd)
        finally:os.close(fd)
    except Refused as exc:raise Refused('different_content' if str(exc)=='different_content' else 'unreadable_content') from None
    except (OSError,ValueError,TypeError,KeyError,RecursionError):raise Refused('unreadable_content') from None

@contextlib.contextmanager
def no_other_record(st,root):
    """The workspace lock held by commit() covers hosts of this version. Older ones only lock their own state folder:
    hold that lock for every other instance too, without waiting. False when one of them, or a host with a state folder
    elsewhere, is recording right now; None when that cannot be told (the caller then leaves recent folders alone)."""
    import fcntl
    from . import instance
    with contextlib.ExitStack() as held:
        free=True;elsewhere=recording(st,root)
        for number in instance.numbers():
            place=instance.state_root(number)
            try:
                if os.path.samefile(place,st.root):continue
                fd=os.open(place/'local-patches.lock',os.O_RDWR|os.O_NOFOLLOW)
            except FileNotFoundError:continue   # it never recorded anything
            except OSError:free=False;continue
            held.callback(os.close,fd)
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:free=False
        yield free and (None if elsewhere is None else not elsewhere)

def recording(st,root):
    """Is a host of this user whose state folder is not a numbered instance's (AGENTJ_STATE_DIR) recording in this
    workspace? It then holds <state>/local-patches.lock and has the workspace open. serve hides its open files: what it holds
    is told by looking for the locked file in the state folders that are known (the control sockets', the numbered instances',
    this one's). None: a hidden lock is in none of them, so it cannot be told."""
    own=ident(root);places=[];hidden=set();device={}
    table=lambda:[line.split() for line in Path('/proc/locks').read_text().splitlines()]
    try:
        locks=table()
        for line in Path('/proc/net/unix').read_text(errors='surrogateescape').splitlines()[1:]:
            path=line.split(None,7)[7:]
            if path and path[0].startswith('/') and Path(path[0]).name==st.sock_path.name:places.append(Path(path[0]).parent)
        mine=os.stat(st.root/'local-patches.lock') if (st.root/'local-patches.lock').exists() else None
    except OSError:return None
    for row in locks:
        if len(row)<6 or row[1]!='FLOCK' or not row[4].isdigit() or row[4]=='0':continue
        proc=Path('/proc')/row[4];disk,inode=row[5].rsplit(':',1);inode=int(inode)
        if mine and inode==mine.st_ino and row[4]==str(os.getpid()):
            device[mine.st_dev]=disk;continue   # btrfs names another device here than stat does
        try:
            if (proc/'status').read_text().split('\nUid:',1)[1].split()[0]!=str(os.getuid()):continue
            lock=workspace=False
            for fd in os.listdir(proc/'fd'):
                with contextlib.suppress(FileNotFoundError):
                    info=os.stat(proc/'fd'/fd);workspace|=[info.st_dev,info.st_ino]==own
                    lock|=info.st_ino==inode and os.path.basename(os.readlink(proc/'fd'/fd))=='local-patches.lock'
            if lock and workspace:return True
        except PermissionError:
            with contextlib.suppress(OSError):
                if b'agentj' in (proc/'cmdline').read_bytes():hidden.add((disk,inode))
        except (OSError,IndexError):   # it ended meanwhile, or this /proc does not show it (hidepid): then its lock is still there
            try:
                if row[4:6] in [now[4:6] for now in table()]:hidden.add((disk,inode))
            except OSError:return None
    if not hidden:return False
    from . import instance
    inodes={inode for _,inode in hidden}
    level=list(dict.fromkeys([*places,st.root,*map(instance.state_root,instance.numbers())]));seen=0
    while level and seen<ENTRIES:
        below=[]
        for place in level:
            if seen>=ENTRIES:break
            with contextlib.suppress(OSError),os.scandir(place) as entries:
                for entry in entries:
                    seen+=1
                    if entry.inode() in inodes:
                        if entry.name=='local-patches.lock':return True
                        with contextlib.suppress(OSError):
                            info=entry.stat(follow_symlinks=False);dev=info.st_dev
                            # a second name of the file proves nothing: the other one may be the lock of a record
                            if info.st_nlink==1:hidden.discard((device.get(dev,f'{os.major(dev):02x}:{os.minor(dev):02x}'),entry.inode()))
                    if entry.is_dir(follow_symlinks=False):below.append(entry.path)
        if not hidden:return False
        level=below
    return None

REPORTED='.backups-reported'   # beside record-backups/: one line for every folder in it the owner has been told about

def reported(root):
    try:
        fd=os.open(REPORTED,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root)
        with open(fd,'rb') as f:return set(f.read(16*LIMIT).decode('ascii','replace').split())
    except OSError:return set()

def report(root,saved):
    fd=os.open(REPORTED,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=root)
    try:os.write(fd,(saved+'\n').encode());os.fsync(fd)
    finally:os.close(fd)

def sweep(st,root,path,content):
    """After a successful record: move the hidden staging folders that failed attempts left behind to the backup folder.
    The record is already complete, so nothing here may turn it into a failure. Returns (backups, kept)."""
    from . import bounded_plan
    moved,kept=[],[]
    try:
        stages=sorted(n for n in os.listdir(root) if STAGE.fullmatch(n))
        with no_other_record(st,root) as free:
            for name in stages:
                try:
                    info=os.stat(name,dir_fd=root,follow_symlinks=False)
                    if not stat.S_ISDIR(info.st_mode):raise Refused('unreadable_content')   # a link is never a record in progress
                    if free is False or free is None and time.time()-info.st_mtime<RECENT:raise Refused('in_use')
                    seen=staged(root,name,content)
                    try:os.mkdir(BACKUPS,0o700,dir_fd=root)
                    except FileExistsError:pass
                    backups=os.open(BACKUPS,DIR,dir_fd=root)
                    try:
                        # The same 24 digits as letters: the log redacts digit runs as phone numbers.
                        saved='record-'+''.join(chr(ord('a')+int(c,16)) for c in name[-24:])
                        os.fsync(root);bounded_plan._rename_exclusive(root,name,backups,saved);os.fsync(backups);os.fsync(root)
                        if named_identity(backups,saved)!=seen:
                            back=put_back(backups,saved,root,name)
                            kept.append({'path':str(path/name if back else path/BACKUPS/saved),'reason':'changed_while_moving'})
                            if not back:report(root,saved)
                    finally:os.close(backups)
                except (OSError,ValueError) as exc:
                    if name in os.listdir(root) and not any(k['path']==str(path/name) for k in kept):kept.append({'path':str(path/name),'reason':str(exc) if type(exc) is Refused else 'move_failed'})
        # Reported from disk against the note beside the backups (a log rotates away): a move that a power cut kept from
        # being reported is reported now.
        backups=os.open(BACKUPS,DIR,dir_fd=root)
        try:
            told=reported(root)
            for saved in sorted(n for n in os.listdir(backups) if re.fullmatch('record-[a-p]{24}',n) and n not in told):
                moved.append(str(path/BACKUPS/saved))
                with contextlib.suppress(OSError):st.log('local_record_residue_moved',id='record',name=BACKUPS+'/'+saved)
                with contextlib.suppress(OSError):report(root,saved)
        finally:os.close(backups)
    except (OSError,ValueError):pass
    return moved,kept

def commit(st,value,work,expected,expected_workspace,live,fresh):
    """fresh() limits how long an approval may wait before work starts; it is checked once, before any
    disk effect. After that only live() counts: a slow computer is neither a changed context nor a damaged record."""
    import fcntl
    from . import bounded_plan
    with st.file_lock('local-patches'):
        if not fresh() or not live():raise Refused('context_changed')
        actual,payload=prepare(value,work)
        if actual!=expected or workspace_snapshot()!=expected_workspace:raise Refused('source_changed')
        home=Path.home();hfd=directory(home)
        try:
            if not current(home,hfd):raise Refused('context_changed')
            try:os.mkdir('.agentj-local',0o700,dir_fd=hfd)
            except FileExistsError:pass
            root=os.open('.agentj-local',DIR,dir_fd=hfd)
            try:
                info=os.fstat(root)
                if info.st_uid!=os.getuid() or info.st_mode&0o077:raise locate(Refused('unsafe_workspace'),info,home/'.agentj-local',closing(home/'.agentj-local',True))
                # local-patches.lock is per state folder; hosts with different ones can share this workspace.
                fcntl.flock(root,fcntl.LOCK_EX)
                raw,data=manifest(root)
                if expected_workspace[0] is not None and ident(root)!=expected_workspace[0] or sha(raw or b'')!=(expected_workspace[1] or sha(b'')):raise Refused('source_changed')
                kind='patches' if actual['kind']=='patch' else 'features';prefix='p' if kind=='patches' else 'f'
                used={row['id'] for row in data[kind]};number=next((i for i in range(1,102) if prefix+str(i) not in used),None)
                name=prefix+str(number);record={**actual,'id':name,'status':'pending_review'}
                if kind=='patches':record['patch']='patches/'+name+'/fix.patch'
                else:record['kind']='symlink'
                row={k:v for k,v in record.items() if k not in ('payload_sha256','install_identity','baseline_identity')}
                data[kind].append(row)
                content={**payload,'record.json':encode(record)+b'\n'}
                slot=(root,home/'.agentj-local',kind,name,used,record,payload)
                seen=residue(*slot) if reached_manifest(root,kind,name) else None
                held=leftover(root,kind,name,content) if seen is None else None;resumed=held is not None
                if not resumed:stage='.record-'+secrets.token_hex(12);os.mkdir(stage,0o700,dir_fd=root);held=os.open(stage,DIR,dir_fd=root)
                try:
                    if not resumed:
                        for path,body in content.items():write(held,path,body)
                    if inventory(held,max_files=MAX_FILES+3)!=content or not live():raise Refused('context_changed')
                    scan(work,[*content.keys(),*content.values(),*strings(row)])
                    if prepare(value,work)[0]!=expected:raise Refused('source_changed')
                    if not current(home/'.agentj-local',root):raise Refused('workspace_changed')
                    if seen is not None:
                        if residue(*slot)!=seen or not live():raise Refused('context_changed')
                        set_aside(st,root,kind,name,seen)
                    backups=backups_of(root,home/'.agentj-local',name)
                    try:os.mkdir(kind,0o700,dir_fd=root)
                    except FileExistsError:pass
                    target=os.open(kind,DIR,dir_fd=root)
                    try:
                        if not resumed:bounded_plan._rename_exclusive(root,stage,target,name)
                        if not published(root,kind,name,held,content):raise Refused('record_recovery_required')
                        os.fsync(target)
                    finally:os.close(target)
                    candidate='.manifest-'+secrets.token_hex(12);newraw=encode(data)+b'\n'
                    scan(work,[newraw,*strings(data)])
                    new_identity=write(root,candidate,newraw)
                    if (not live() or not current(home/'.agentj-local',root)
                            or named_identity(root,candidate)!=new_identity
                            or resumed and not published(root,kind,name,held,content)):raise Refused('record_recovery_required')
                    # Keep the displaced manifest as a private recovery receipt. Never unlink
                    # a mutable name or perform a byte-only rollback that may move an unknown object.
                    if raw is None:bounded_plan._rename_exclusive(root,candidate,root,'MANIFEST.json')
                    else:
                        old_fd=os.open('MANIFEST.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root)
                        try:
                            old_identity=ident(old_fd)
                            if os.read(old_fd,LIMIT+1)!=raw:raise Refused('record_recovery_required')
                            exchange(root,candidate,'MANIFEST.json')
                            if (read(root,candidate)!=raw or named_identity(root,candidate)!=old_identity):raise Refused('record_recovery_required')
                        finally:os.close(old_fd)
                    if (read(root,'MANIFEST.json')!=newraw or named_identity(root,'MANIFEST.json')!=new_identity
                            or not current(home/'.agentj-local',root)):raise Refused('record_recovery_required')
                    if not published(root,kind,name,held,content):raise Refused('record_recovery_required')
                    os.fsync(root)
                    moved,kept=sweep(st,root,home/'.agentj-local',content);backups=[*backups,*moved]
                    return {'ok':True,'id':name,'kind':actual['kind'],'applied':False,'official_fix_verified':False,
                            **({'residue_backups':backups} if backups else {}),**({'residue_kept':kept,'residue_help':KEPT_HELP} if kept else {})}
                finally:os.close(held)
            finally:os.close(root)
        finally:os.close(hfd)

async def handle(host,request):
    from . import application_ingress, task_create, codex_perm, provenance
    try:
        if not sys.platform.startswith('linux'):raise Refused('record_platform_unsupported')
        frame=application_ingress.current(host)
        if frame is None or frame.kind=='task_local' or not isinstance(request,dict) or set(request)!={'cmd','contract','sha256'} or request['cmd']!='local_record':raise Refused('owner_application_required')
        actor=host.agent;send=getattr(actor,'cur_send',None)
        if frame.kind!='terminal' and not provenance.owner_intent(provenance.turn_source(actor),send):raise Refused('owner_application_required')
        work=(host.agent_cfg or {}).get('dir');cfg=host.agent_cfg
        first=task_create._write_ceiling(host,work)
        if codex_perm.mode_of(first[1].get('sandbox'))!='danger-full-access':raise Refused('native_full_access_required')
        value=copy.deepcopy(request['contract'])
        if request['sha256']!=sha(encode(value)):raise Refused('contract_hash_mismatch')
        prepared,payload=await asyncio.to_thread(prepare,value,work)
        old_workspace=await asyncio.to_thread(workspace_snapshot)
        inp={'purpose':'private_local_record','kind':prepared['kind'],'installation':prepared['install_root'],'record_sha256':sha(encode(prepared)),
             'files':prepared.get('files') or list(prepared.get('source_sha256',{})), 'source':prepared.get('path') or value.get('baseline_root'),
             'description':value['description'],'validation':value['validation'],'rollback':value['rollback'],
             'entry':prepared.get('entry'),'baseline_origin':prepared.get('baseline_origin'),'effect':'Record only; no apply, relink, commands or official repair claim. / 仅保存记录，不应用、不挂接、不执行命令、不宣称官方修复。'}
        def context_live():
            try:
                ceiling=task_create._write_ceiling(host,work)
                return (frame.worker_live() and getattr(actor,'cur_send',None) is send
                        and (frame.kind=='terminal' or provenance.owner_intent(provenance.turn_source(actor),send)) and host.agent_cfg is cfg and all(a is b for a,b in zip(first[:3],ceiling[:3])) and first[3]==ceiling[3])
            except (task_create.Refused,OSError):return False
        input_sha=sha(encode(inp))
        answer=await host.ask(TOOL,inp,grant_info=True,batch=False,require_passkey=True)
        grant=answer.get('grant_info') or {};until=time.monotonic()+min(30,host.ask_ttl)
        from . import approval_level
        if (sha(encode(inp))!=input_sha or answer.get('behavior')!='allow' or not (grant.get('uv') is True or approval_level.zero_card_proof(host,grant)) or not grant.get('device') or not grant.get('rid') or not grant.get('sign_pub') or host.st.sign_key(grant['device'])!=grant['sign_pub']):raise Refused('fresh_owner_uv_required')
        def live():return context_live() and host.st.sign_key(grant['device'])==grant['sign_pub']
        def fresh():return time.monotonic()<=until
        result=await asyncio.to_thread(commit,host.st,value,work,prepared,old_workspace,live,fresh)
        host.st.log('local_record_created',id=result['id'],kind=result['kind'],rid=grant['rid'])
        return result
    except Refused as exc:return {'ok':False,'error':str(exc),**({'message':exc.message} if exc.message else {}),**getattr(exc,'details',{})}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):return {'ok':False,'error':'local_record_unavailable'}

def command(args):
    from . import names
    from .state import State
    try:
        if not args.contract or getattr(args,'id',None):raise Refused('contract_required')
        fd=os.open(args.contract,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>16000:raise Refused('invalid_contract')
            raw=os.read(fd,16001)
        finally:os.close(fd)
        value=json.loads(raw);result=names.ctl_call(State(),{'cmd':'local_record','contract':value,'sha256':sha(encode(value))},timeout=900)
        if not result:result={'ok':False,'error':'host_unavailable'}
    except names.ServeBusy:result={'ok':False,'error':'outcome_unknown_inspect_inventory_before_retry'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):result={'ok':False,'error':'invalid_record_contract'}
    print(json.dumps(result,ensure_ascii=False));return 0 if result.get('ok') else 2
