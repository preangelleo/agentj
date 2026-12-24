"""The relink fixture server plus exact stop points: argv = root, mode, hook.

hook 'die:N'  SIGKILL right before the N-th disk step of the first commit (nothing is flushed or cleaned up)
hook 'pause'  hold the first published record until <root>/resume exists; <root>/paused says it is held
RESIDUE_STATE names another state folder, i.e. a second host that shares this HOME.
A lock that really blocks leaves <root>/waiting."""
import _hermetic  # noqa
import asyncio
import fcntl
import os
from pathlib import Path
import signal
import sys
import time
import _p0308_local_relink_server as fixture
from agentj import bounded_plan, local_record
from agentj.state import State

root,hook=Path(sys.argv[1]),sys.argv[3]
if os.environ.get('RESIDUE_STATE'):fixture.State=lambda _:State(Path(os.environ['RESIDUE_STATE']))

flock=fcntl.flock
def observed(fd,how):
    if how==fcntl.LOCK_EX:
        try:return flock(fd,how|fcntl.LOCK_NB)
        except BlockingIOError:(root/'waiting').touch()
    return flock(fd,how)
fcntl.flock=observed

if hook.startswith('die:'):
    left=[int(hook[4:])];armed=[False]
    def step(name):
        if not armed[0]:return
        left[0]-=1
        if left[0]:return
        (root/'died-before').write_text(name);os.kill(os.getpid(),signal.SIGKILL)
    def stepped(owner,name):
        original=getattr(owner,name)
        def call(*a,**k):
            step(name+':'+str(a[-1]) if name=='_rename_exclusive' else name);return original(*a,**k)
        return call
    class Os:
        mkdir=staticmethod(stepped(os,'mkdir'));fsync=staticmethod(stepped(os,'fsync'))
        def __getattr__(self,name):return getattr(os,name)
    local_record.os=Os()
    for owner,name in ((bounded_plan,'_rename_exclusive'),(local_record,'exchange'),(local_record,'named_identity')):setattr(owner,name,stepped(owner,name))
    log=State.log
    def logged(self,*a,**k):step('log');return log(self,*a,**k)
    State.log=logged
    commit=local_record.commit
    def dying(*a):
        armed[0]=True;result=commit(*a);step('reply');armed[0]=False;return result
    local_record.commit=dying
elif hook=='pause':
    rename=bounded_plan._rename_exclusive
    def held(srcfd,src,dstfd,dst):
        rename(srcfd,src,dstfd,dst)
        if dst=='f1' and not (root/'paused').exists():
            (root/'paused').touch()
            while not (root/'resume').exists():time.sleep(.01)
    bounded_plan._rename_exclusive=held

if __name__=='__main__':asyncio.run(fixture.main())
