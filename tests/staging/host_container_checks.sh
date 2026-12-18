#!/usr/bin/env bash
# Runs INSIDE the staging host container (deploy/staging/host, see test_staging_host.py) as root, after its entrypoint ran setup-host.sh
# and started sshd and the socat relay. The private keys of `tools.staging init` are at /tmp/keys/{tunnel,verb,upload}. `db` resolves to
# 127.0.0.1 here (--add-host), where a fake Postgres answers "PG5432". Prints "PASS <name>" or "FAIL <name> <why>"; always exits 0.
set -u
export K=/tmp/keys   # exported: the sftp checks run SF in a child bash
R=/srv/memes/it
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1 ${2:-}"; }
check() { local n=$1; shift; if "$@" >/tmp/out.$$ 2>&1; then pass "$n"; else fail "$n" "rc=$? $(head -c 300 /tmp/out.$$ | tr '\n' ' ')"; fi; }
S() { ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o IdentitiesOnly=yes -o LogLevel=ERROR -o ConnectTimeout=5 "$@"; }

cat > /tmp/listener.py <<'PY'
import socket, sys, threading
def serve(port):
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", port)); s.listen(8)
    while True:
        c, _ = s.accept(); c.sendall(b"PG%d\n" % port); c.close()
for p in (5432, 6434):
    threading.Thread(target=serve, args=(p,), daemon=True).start()
threading.Event().wait()
PY
python3 /tmp/listener.py & LISTENER=$!
sleep 1

# ------------------------------------------------------------------------------------------------------------------ the provisioning
check marker_written test -f /var/lib/staging-host/setup.done
check sshd_listening pgrep -x sshd
check socat_relay_running pgrep -x socat
check sshd_config_valid sshd -t
check dropin_is_prods_template bash -c "sed 's|@ADMIN_USER@|staging|' /opt/deploy/prod/sshd/memes-sync.conf | cmp - /etc/ssh/sshd_config.d/00-memes-sync.conf"
check gate_installed_from_prod cmp /opt/deploy/prod/memesync-gate.py /opt/memes/memesync-gate.py
T() { sshd -T -C "user=$1,host=h,addr=1.2.3.4" 2>/dev/null; }
check sshd_password_auth_off bash -c "$(declare -f T); T memesync-it | grep -qx 'passwordauthentication no'"
check sshd_it_permitopen bash -c "$(declare -f T); T memesync-it | grep -qx 'permitopen 127.0.0.1:6436'"
check host_keys_persisted bash -c "ls /var/lib/staging-host/hostkeys/etc/ssh/ssh_host_ed25519_key && cmp /var/lib/staging-host/hostkeys/etc/ssh/ssh_host_ed25519_key /etc/ssh/ssh_host_ed25519_key"
check admin_key_has_no_private_half bash -c "test \$(grep -c . /home/staging/.ssh/authorized_keys) = 1 && ! grep -rq 'PRIVATE KEY' /home /root /var/lib/staging-host/setup.done"
check images_owner_mode test "$(stat -L -c '%U %G %a' $R/images)" = "memesync-it memesync-it 2755"
check bug_reports_owner_mode test "$(stat -c '%u %G %a' $R/bug-reports)" = "10001 memesync-it 2775"
check contributions_inbox_owner_mode test "$(stat -c '%u %G %a' $R/contributions-inbox)" = "10001 memesync-it 2775"
check images_work_retired_one_mount bash -c "for d in images work retired; do [ \"\$(readlink $R/\$d)\" = files/\$d ] || exit 1; done"
# the reason for the single mount: the gate account can rename from work/ into images/ (no EXDEV)
check rename_work_to_images su -s /bin/sh memesync-it -c "echo x > $R/work/t3.tmp && python3 -c 'import os; os.rename(\"$R/work/t3.tmp\", \"$R/images/t3.tmp\")' && rm $R/images/t3.tmp"

# ------------------------------------------------------------------------------------------------------------------ verb key
VERB="-i $K/verb memesync-it@127.0.0.1"
out=$(S $VERB handshake 2>&1); rc=$?
check verb_handshake_runs_gate bash -c "[ $rc -eq 0 ] && echo '$out' | grep -q '\"environment\": \"it\"'"
echo "LOG handshake: rc=$rc out=$out"
S $VERB pull-list > /tmp/pull.out 2>/tmp/pull.err; rc=$?
check verb_pull_list_through_gate bash -c "[ $rc -eq 0 ] && tr '\0' '\n' < /tmp/pull.out | grep -q \"^f	12	.*	20261203T000000Z_00000000-0000-0000-0000-000000000001.json\$\""
echo "LOG pull-list: rc=$rc out=$(tr '\0' '|' < /tmp/pull.out) err=$(cat /tmp/pull.err)"
# auth A6: the same verbs on the contributions inbox (the bind mount the backend writes). The backend's `.uploading` staging directory is
# skipped (one record only); delete-verified with the right sha256 deletes the file through the gate group.
INBOX_NAME=00000000-0000-4000-8000-000000000001.jpg
S $VERB pull-list inbox > /tmp/pullin.out 2>/tmp/pullin.err; rc=$?
check verb_pull_list_inbox_through_gate bash -c "[ $rc -eq 0 ] && [ \"\$(tr '\0' '\n' < /tmp/pullin.out | grep -c .)\" = 1 ] && tr '\0' '\n' < /tmp/pullin.out | grep -q \"^f	9	.*	$INBOX_NAME\$\""
echo "LOG pull-list inbox: rc=$rc out=$(tr '\0' '|' < /tmp/pullin.out) err=$(cat /tmp/pullin.err)"
INBOX_SHA=$(sha256sum "$R/contributions-inbox/$INBOX_NAME" | cut -d' ' -f1)
printf '%s\0%s\0' "$INBOX_SHA" "$INBOX_NAME" | S $VERB delete-verified inbox > /tmp/delin.out 2>/tmp/delin.err; rc=$?
check verb_delete_verified_inbox_through_gate bash -c "[ $rc -eq 0 ] && [ ! -e $R/contributions-inbox/$INBOX_NAME ] && tr '\0' '\n' < /tmp/delin.out | grep -qx \"deleted	$INBOX_NAME\""
echo "LOG delete-verified inbox: rc=$rc out=$(tr '\0' '|' < /tmp/delin.out) err=$(cat /tmp/delin.err)"
# A real FIFO in the inbox (the backend uid owns it and can make one): an anomaly, and delete-verified keeps it, without blocking.
FIFO_NAME=00000000-0000-4000-8000-0000000000fe.jpg
mkfifo "$R/contributions-inbox/$FIFO_NAME" && python3 -c "import os,time,sys; t=time.time()-7200; os.utime(sys.argv[1], (t, t))" "$R/contributions-inbox/$FIFO_NAME"
timeout 30 bash -c "$(declare -f S); S $VERB pull-list inbox" > /tmp/fifo.out 2>&1; rc=$?
check verb_pull_list_inbox_reports_a_fifo bash -c "[ $rc -eq 0 ] && tr '\0' '\n' < /tmp/fifo.out | grep -q \"^anomaly:not_regular:p	.*	$FIFO_NAME\$\""
printf '%s\0%s\0' "$(printf 0%.0s $(seq 64))" "$FIFO_NAME" | timeout 30 bash -c "$(declare -f S); S $VERB delete-verified inbox" > /tmp/fifo.out 2>&1; rc=$?
check verb_delete_verified_inbox_keeps_a_fifo bash -c "[ $rc -eq 1 ] && [ -p $R/contributions-inbox/$FIFO_NAME ] && tr '\0' '\n' < /tmp/fifo.out | grep -q \"^not_regular	$FIFO_NAME\$\""
rm -f "$R/contributions-inbox/$FIFO_NAME"
# The race a real FIFO cannot show from outside: swapped in right after the gate's lstat (simulated by dressing the lstat of a FIFO as an
# old regular file). pull-list, pull-tar and delete-verified of both directories must refuse it at once (O_NONBLOCK, then fstat), never
# block in open() (delete-verified would hold gate.lock and every later locked verb would answer lock_busy).
cat > /tmp/gatefifo.py <<'PY'
import importlib.util, io, os, stat, sys, tempfile, threading, time
spec = importlib.util.spec_from_file_location("gate", sys.argv[1])
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
root = tempfile.mkdtemp()
for d in ("images", "work", "incoming", "bug", "inbox", "backups", "facts"):
    os.mkdir(os.path.join(root, d))
conf = os.path.join(root, "gate.conf")
with open(conf, "w") as fh:
    fh.write("[it]\nprobe_require_other_read = false\nlock_timeout_s = 2\n" + "".join(
        "%s = %s\n" % (k, os.path.join(root, d)) for k, d in (("base_path", "images"), ("work_dir", "work"), ("incoming_dir", "incoming"),
        ("bug_reports_dir", "bug"), ("contributions_inbox_dir", "inbox"), ("backups_dir", "backups"), ("facts_dir", "facts"))))
os.chmod(conf, 0o644)
real_lstat = g.Dir.lstat
cases = (("inbox", "00000000-0000-4000-8000-0000000000ff.jpg", " inbox"), ("bug", "20261203T000000Z_00000000-0000-0000-0000-0000000000ff.json", ""))
names = {c[1] for c in cases}
class LooksRegular:
    def __init__(self, real):
        for f in ("st_ino", "st_dev", "st_uid", "st_gid"):
            setattr(self, f, getattr(real, f))
        self.st_mode, self.st_nlink, self.st_size = stat.S_IFREG | 0o644, 1, 0
        self.st_mtime = time.time() - 3600
        self.st_mtime_ns = int(self.st_mtime * 1e9)
g.Dir.lstat = lambda self, n: LooksRegular(real_lstat(self, n)) if n in names else real_lstat(self, n)
def run(command, stdin=b""):
    out, err, box = io.BytesIO(), io.StringIO(), {}
    t = threading.Thread(target=lambda: box.update(code=g.main(["gate", "it"], {"SSH_ORIGINAL_COMMAND": command, "MEMESYNC_GATE_CONF": conf},
                                                               io.BytesIO(stdin), out, err)), daemon=True)
    t.start()
    t.join(10)
    return ("HANG", b"", "") if t.is_alive() else (box["code"], out.getvalue(), err.getvalue())
bad = []
for d, name, suffix in cases:
    os.mkfifo(os.path.join(root, d, name))
    for verb, stdin, ok in (("pull-list", b"", lambda c, o, e: c == 0 and o.startswith(b"anomaly:unreadable")),
                            ("pull-tar", (name + "\0").encode(), lambda c, o, e: c == 1 and "not_regular" in e),
                            ("delete-verified", ("0" * 64 + "\0" + name + "\0").encode(), lambda c, o, e: c == 1 and o.startswith(b"not_regular"))):
        code, out, err = run(verb + suffix, stdin)
        print(d, verb, code, out[:60], err.strip())
        if code == "HANG" or not ok(code, out, err):
            bad.append(d + ":" + verb)
print("BAD" if bad else "ALL_OK", bad)
sys.stdout.flush()
os._exit(1 if bad else 0)
PY
check gate_fifo_swap_never_blocks timeout 120 python3 /tmp/gatefifo.py /opt/memes/memesync-gate.py
out=$(S $VERB 'sh -c id' 2>&1); rc=$?
check verb_shell_refused bash -c "[ $rc -eq 2 ] && echo '$out' | grep -q unknown_verb && ! echo '$out' | grep -q uid="

# ------------------------------------------------------------------------------------------------------------------ tunnel key
banner_through() { # key local_port remote_target -> what a connection through the forward receives
  S -f -N -i "$K/$1" -L "$2:$3" memesync-it@127.0.0.1 >/dev/null 2>&1 || { echo "ssh-failed"; return; }
  sleep 1
  python3 - "$2" <<'PY'
import socket, sys
s = socket.socket(); s.settimeout(3)
try:
    s.connect(("127.0.0.1", int(sys.argv[1]))); data = s.recv(64)
except OSError:
    data = b""
print(data.decode(errors="replace").strip() or "nothing")
PY
  pkill -f "ssh .*-L $2:" || true
}
check tunnel_reaches_postgres_through_socat test "$(banner_through tunnel 18436 127.0.0.1:6436)" = PG5432
check tunnel_not_other_port test "$(banner_through tunnel 18434 127.0.0.1:6434)" = nothing
check tunnel_not_db_directly test "$(banner_through tunnel 18432 db:5432)" = nothing
check tunnel_not_sshd test "$(banner_through tunnel 18022 127.0.0.1:22)" = nothing
check verb_key_cannot_forward test "$(banner_through verb 18437 127.0.0.1:6436)" = nothing
out=$(S -i "$K/tunnel" memesync-it@127.0.0.1 id 2>&1); rc=$?
check tunnel_runs_nothing bash -c "[ $rc -ne 0 ] && ! echo '$out' | grep -q uid="

# ------------------------------------------------------------------------------------------------------------------ upload key
head -c 2048 /dev/urandom > /tmp/x.tar
SF() { sftp -q -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o IdentitiesOnly=yes -o LogLevel=ERROR -i "$K/upload" -b - memeup-it@127.0.0.1; }
check upload_lands_in_chroot bash -c "$(declare -f SF); printf 'put /tmp/x.tar /incoming/t3.tar.part\nrename /incoming/t3.tar.part /incoming/t3.tar\n' | SF && cmp /tmp/x.tar $R/staging/incoming/t3.tar"
check upload_cannot_list_etc bash -c "$(declare -f SF); ! echo 'ls /etc' | SF"
check upload_cannot_see_images bash -c "$(declare -f SF); ! echo 'ls /images' | SF"
out=$(S -i "$K/upload" memeup-it@127.0.0.1 id 2>&1); rc=$?
check upload_no_shell bash -c "! echo '$out' | grep -q uid="
out=$(S -i "$K/upload" memesync-it@127.0.0.1 handshake 2>&1); rc=$?
check upload_key_not_valid_for_verb_account bash -c "[ $rc -ne 0 ] && ! echo '$out' | grep -q environment"

# ------------------------------------------------------------------------------------------------------------------ passwords
echo 'staging:t3-password-not-a-secret' | chpasswd
out=$(ssh -o BatchMode=yes -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR staging@127.0.0.1 true 2>&1); rc=$?
check password_login_refused bash -c "[ $rc -ne 0 ] && echo '$out' | grep -q 'Permission denied (publickey)'"
usermod -p '*' staging

# ------------------------------------------------------------------------------------------------------------------ gate.conf (E4)
# The container runs without STAGING_GATE_FREE_FLOOR_PCT: the [it] floor is the staging default 2; every other key is the example's
# [general] value with /general -> /it (what setup-host.sh writes), and no other section exists.
cat > /tmp/gateconf.py <<'PY'
import configparser, sys
def load(text):
    c = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#",)); c.read_string(text); return c
conf = load(open("/etc/memes/gate.conf", encoding="utf-8").read())
example = load(open("/opt/deploy/prod/gate.conf.example", encoding="utf-8").read())
want = {k: v.replace("/general", "/it") for k, v in example["general"].items()}
got = dict(conf["it"])
what = sys.argv[1]
if what == "floor":
    sys.exit(0 if got.get("free_floor_pct") == "2" else "floor=%r" % got.get("free_floor_pct"))
if what == "others":
    diff = {k: (got.get(k), v) for k, v in want.items() if k != "free_floor_pct" and got.get(k) != v}
    extra = set(got) - set(want)
    sys.exit(0 if not diff and not extra else "diff=%r extra=%r" % (diff, extra))
if what == "sections":
    sys.exit(0 if conf.sections() == ["it"] else "sections=%r" % conf.sections())
PY
check gate_conf_root_0644 test "$(stat -c '%U %G %a' /etc/memes/gate.conf)" = "root root 644"
check gate_conf_it_floor_default python3 /tmp/gateconf.py floor
check gate_conf_it_other_keys_from_example python3 /tmp/gateconf.py others
check gate_conf_only_it_section python3 /tmp/gateconf.py sections

kill "$LISTENER" 2>/dev/null
echo DONE
exit 0
