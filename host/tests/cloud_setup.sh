#!/usr/bin/env bash
# Run host tests in a cloud container the way the qualification machine does: as an ordinary user who owns the checkout, on
# Python 3.13, with a short writable TMPDIR and none of the cloud session's environment. (vr-cloud-host-test-env-1222)
#
#   bash agentjarvis/host/tests/cloud_setup.sh                      prepare only
#   bash agentjarvis/host/tests/cloud_setup.sh test_p44.py …        prepare (seconds when done before) and run these files
#   bash agentjarvis/host/tests/cloud_setup.sh --cloud-13           the 13 files of vr-cloud-host-test-env-1222
#
# Start it as root (cloud sessions are). Everything it makes is under $BASE plus the user $RUN_USER and apt packages; the
# checkout you work in is only read: each start copies it, uncommitted changes included, to $BASE/repo.
# Files run one after another on purpose: several tests hold a 0.1–3 s deadline and fail when the cores are oversubscribed.
# Each file's command is `python3 -m unittest discover -v -s tests -p <file>` in agentjarvis/host, with an empty home and TMPDIR of
# its own. Full output in $BASE/logs; the table, tab-separated, in $BASE/logs/summary.tsv; every skip is printed with its reason.
set -euo pipefail
umask 022                                  # root's may be 0077: what is installed below must be readable for the user

BASE=/srv/ajtest
RUN_USER=ajtest
NODE=22.24.0
CLOUD_13=(test_0311_isolation_default_off test_0313_legacy_resume test_0319_s1_readonly test_0372_unfenced_confirm test_controls
          test_p292_slow_disk test_p414_bang test_p44 test_p53_native test_p53_orders test_p543_owner_avatar
          test_p80_claude_inbound test_plaza_install_card)

say() { printf 'cloud_setup: %s\n' "$*"; }
die() { printf 'cloud_setup: %s\n' "$*" >&2; exit 2; }

[[ $(uname -s) == Linux ]] || die "Linux only"
[[ $(id -u) == 0 ]] || die "start it as root; the tests themselves run as $RUN_USER"
src="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../../.." && pwd -P)"
[[ $src != "$BASE"/* ]] || die "start it from your own checkout, not from the copy in $BASE"
host=$BASE/repo/agentjarvis/host
venv=$host/.venv

tests=()
for a in "$@"; do
  case $a in
    --cloud-13) tests+=("${CLOUD_13[@]}") ;;
    -*) die "unknown option $a (see the head of this file)" ;;
    *) a=$(basename "$a" .py)
       [[ -f $src/agentjarvis/host/tests/$a.py ]] || die "no such test: tests/$a.py"
       tests+=("$a") ;;
  esac
done

# ---- programs (command:package)
need=()
for p in bwrap:bubblewrap sqlite3:sqlite3 git:git tmux:tmux rsync:rsync setpriv:util-linux ip:iproute2 ps:procps \
         crontab:cron systemd-run:systemd curl:curl; do
  command -v "${p%%:*}" >/dev/null || need+=("${p#*:}")
done
if ((${#need[@]})); then
  say "installing ${need[*]}"
  export DEBIAN_FRONTEND=noninteractive
  { apt-get update -q && apt-get install -yq --no-install-recommends ca-certificates "${need[@]}"; } >/tmp/cloud_setup-apt.log 2>&1 \
    || die "apt-get could not install ${need[*]}; see /tmp/cloud_setup-apt.log"
fi

# ---- the user, its folders, /tmp
mkdir -p "$BASE" "$BASE/logs"
chmod 755 "$BASE"
id "$RUN_USER" >/dev/null 2>&1 || useradd --home-dir "$BASE/home" --no-create-home --shell /bin/bash "$RUN_USER"
[[ $(getent passwd "$RUN_USER" | cut -d: -f6) == "$BASE/home" ]] || die "user $RUN_USER exists with another home"
fresh_home() {                             # before every file: some tests leave files there
  rm -rf "$BASE/home" || { sleep 1; rm -rf "$BASE/home"; }     # a process that is just ending may still write
  install -d -m 700 -o "$RUN_USER" -g "$RUN_USER" "$BASE/home"
}
fresh_home
chown "$RUN_USER": "$BASE/logs"
chmod 1777 /tmp

# ---- the checkout, owned by the user
rsync -a --delete --exclude=/agentjarvis/host/.venv --exclude=__pycache__ --chown="$RUN_USER:$RUN_USER" "$src/" "$BASE/repo/"

# ---- Python 3.13 + the locked dependencies + pip / setuptools / wheel (test_0319's pip case needs them)
if [[ ! -x $BASE/bin/uv ]]; then
  install -d "$BASE/bin"
  if command -v uv >/dev/null; then
    install -m 755 "$(readlink -f "$(command -v uv)")" "$BASE/bin/uv"
  else
    say "installing uv from PyPI"
    python3 -m venv "$BASE/uv-venv" 2>/dev/null || {
      rm -rf "$BASE/uv-venv"
      { apt-get update -q && apt-get install -yq --no-install-recommends python3 python3-venv; } >/tmp/cloud_setup-apt.log 2>&1 \
        || die "no uv and no python3-venv; see /tmp/cloud_setup-apt.log"
      python3 -m venv "$BASE/uv-venv"; }
    "$BASE/uv-venv/bin/pip" install -q --disable-pip-version-check uv
    install -m 755 "$BASE/uv-venv/bin/uv" "$BASE/bin/uv"
  fi
fi
# Node 22 or newer: test_controls signs with protocol/wire.js (no node: that case skips; Ubuntu's node 18: it fails to load).
# A cloud image has it outside the user's PATH (/opt/node22/bin).
if [[ ! -x $BASE/bin/node ]]; then
  n=$(command -v node || true)
  if [[ -n $n ]] && (($("$n" -p 'process.versions.node.split(".")[0]') >= 22)); then
    install -m 755 "$(readlink -f "$n")" "$BASE/bin/node"
  else
    case $(uname -m) in x86_64) arch=x64 ;; aarch64) arch=arm64 ;; *) die "install Node 22 or newer first" ;; esac
    f=node-v$NODE-linux-$arch
    say "installing Node $NODE from nodejs.org"
    dl=$(mktemp -d)
    curl -fsS --retry 3 -o "$dl/$f.tar.gz" "https://nodejs.org/dist/v$NODE/$f.tar.gz"
    curl -fsS --retry 3 "https://nodejs.org/dist/v$NODE/SHASUMS256.txt" | grep " $f.tar.gz\$" >"$dl/sum"
    (cd "$dl" && sha256sum -c --quiet sum) || die "Node checksum mismatch"
    tar -xzf "$dl/$f.tar.gz" -C "$dl" "$f/bin/node"
    install -m 755 "$dl/$f/bin/node" "$BASE/bin/node"
    rm -rf "$dl"
  fi
fi
want=$(cat "$host/uv.lock" "$host/pyproject.toml" | sha256sum)
pip_ok() { "$venv/bin/python" -c 'import pip, setuptools, wheel' 2>/dev/null; }
[[ ! -d $BASE/python ]] || chmod -R a+rX "$BASE/python"       # also heals one downloaded under umask 0077
if [[ ! -x $venv/bin/python || $(cat "$BASE/venv.stamp" 2>/dev/null) != "$want" ]] || ! pip_ok; then
  say "building the Python 3.13 environment"
  rm -rf "$venv" "$BASE/venv.stamp"
  # copy, never hard-link: the files change owner below. A Python uv downloads must be readable for the user as well.
  export UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR=$BASE/python
  (cd "$host" && "$BASE/bin/uv" sync -q --frozen --python 3.13 \
     && "$BASE/bin/uv" pip install -q --python "$venv/bin/python" pip setuptools wheel)
  pip_ok || die "pip / setuptools / wheel are not in the test environment"
  [[ ! -d $BASE/python ]] || chmod -R a+rX "$BASE/python"
  chown -R "$RUN_USER": "$venv"            # the owner's own install is writable (else `agentj update` answers read_only)
  printf '%s\n' "$want" >"$BASE/venv.stamp"
fi

as_user() {                                # env -i: nothing of the cloud session (tokens, CLAUDE*, proxies, TMPDIR) gets in
  setpriv --reuid "$RUN_USER" --regid "$RUN_USER" --init-groups --inh-caps=-all \
    env -i HOME="$BASE/home" USER="$RUN_USER" LOGNAME="$RUN_USER" SHELL=/bin/bash LANG=C.UTF-8 TERM=dumb TMPDIR="$tmp" \
    PATH="$venv/bin:$BASE/bin:/usr/local/bin:/usr/bin:/bin" "$@"
}
tmp=
fresh_tmp() {                              # short: AF_UNIX paths are capped at 108 bytes
  [[ -z $tmp ]] || rm -rf "$tmp"
  tmp=$(mktemp -d /tmp/ajt.XXXXXX)
  chown "$RUN_USER": "$tmp"
}
trap 'rm -rf "$tmp"' EXIT
fresh_tmp
as_user python3 -c 'import ssl, pip, setuptools, wheel, agentj' \
  || die "$RUN_USER cannot use the Python environment (permissions?)"

# ---- what is still missing here (reported, never worked around)
as_user bwrap --ro-bind / / --proc /proc --dev /dev --unshare-user --unshare-pid true 2>/dev/null \
  || say "MISSING user namespaces for $RUN_USER: bwrap cannot start, fenced tests skip or fail"
[[ -f $src/release/local_install.py ]] \
  || say "MISSING release/local_install.py (not in this repository): the 'gray' half of test_0313_legacy_resume cannot run"
git -c safe.directory='*' -C "$src" cat-file -e 'cc59f910de^{commit}' 2>/dev/null \
  || say "MISSING commit cc59f910de (snapshot history): test_0319 test_fence_true_argv_matches_main skips"
say "ready: $(as_user python3 -V), user $RUN_USER, $(git -c safe.directory='*' -C "$src" rev-parse --short HEAD)$(
  [[ -z $(git -c safe.directory='*' -C "$src" status --porcelain) ]] || printf ' + uncommitted changes')"
((${#tests[@]})) || exit 0

read -r load _ </proc/loadavg
((${load%.*} < $(nproc))) || say "load $load on $(nproc) cores: tests with short deadlines may fail; stop other work first"
bad=0
tsv=$BASE/logs/summary.tsv
printf 'file\tcommand\tuser\tpass\tfail\tskip\texit\n' >"$tsv"
printf '%-36s %5s %5s %5s %5s\n' file ran pass fail skip
for t in "${tests[@]}"; do
  log=$BASE/logs/$t.log
  rc=0
  fresh_home
  fresh_tmp
  (cd "$host" && as_user python3 -m unittest discover -v -s tests -p "$t.py") >"$log" 2>&1 </dev/null || rc=$?
  ran=$(sed -n 's/^Ran \([0-9]*\) tests\{0,1\} in .*/\1/p' "$log" | tail -1)
  skip=$(tail -1 "$log" | sed -n 's/.*skipped=\([0-9]*\).*/\1/p')
  # one test with several failing subtests counts once
  fail=$(grep -oE '^(FAIL|ERROR): [^ ]+ \([^)]*\)' "$log" | sed 's/^[A-Z]*: //' | sort -u | wc -l || true)
  pass=$((${ran:-0} - fail - ${skip:-0}))
  printf '%-36s %5s %5s %5s %5s%s\n' "$t" "${ran:-0}" "$pass" "$fail" "${skip:-0}" \
    "$( ((rc == 0)) || echo "  exit $rc, see $log")"
  sed -nE 's/^(test[^ ]*) .*\.\.\. skipped (.*)$/    skipped \1: \2/p; s/^.*\.\.\. skipped (.*)$/    skipped: \1/p' "$log" | sort -u
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$t" "python3 -m unittest discover -v -s tests -p $t.py" "$RUN_USER" "$pass" "$fail" \
    "${skip:-0}" "$rc" >>"$tsv"
  ((rc == 0)) || bad=1
done
exit $bad
