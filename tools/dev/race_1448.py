"""Card 1448 race check against the real local office (wall + MySQL 8.4), through the real path:
two paired sessions of one desk (each its own MILL_SESSION), the bridge, one /ws, the office
running that socket's frames concurrently. Each round fires the same write from both sessions
at once and records what each got and what the book holds after."""
import json, os, subprocess, sys, time, uuid
from agent_coord.client.seat import sock

M = [sys.executable, "-m", "agent_coord"]
ROUNDS = int(os.environ.get("ROUNDS", "20"))
ep = {"sock": os.environ["MILL_SOCK"], "secret": os.environ["MILL_SESSION"]}

def session(label):
    code = sock.call(ep, {"op": "pair", "secret": ep["secret"], "label": label})["code"]
    got = sock.call(ep, {"op": "pair_redeem", "code": code})
    env = dict(os.environ, MILL_SESSION=got["secret"])
    return got["name"], env

def run(args, env):
    return subprocess.Popen(M + args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

def both(args_a, args_b, ea, eb):
    pa, pb = run(args_a, ea), run(args_b, eb)
    oa, ea_ = pa.communicate(); ob, eb_ = pb.communicate()
    return (pa.returncode, oa, ea_), (pb.returncode, ob, eb_)

def last_json(out):
    for ln in reversed(out.strip().splitlines()):
        try:
            return json.loads(ln)
        except ValueError:
            continue
    return {}

def root(args):
    r = subprocess.run(M + args, capture_output=True, text=True)
    return r.returncode, last_json(r.stdout), r.stderr

na, ea = session("race a"); nb, eb = session("race b")
report = {"sessions": [na, nb], "claim": [], "mark": [], "hold": [], "drop": []}
tag = uuid.uuid4().hex[:6]
for i in range(ROUNDS):
    need = "race-%s-%d" % (tag, i)
    rc, o, e = root(["create", "todo", "Office", need])
    (ra, oa, _), (rb, ob, _) = both(["claim", "Office", need], ["claim", "Office", need], ea, eb)
    rc, card, _ = root(["todo", "Office", need])
    report["claim"].append({"rc": [ra, rb], "card": card.get("result", card)})
    # mark: one letter to this desk, both sessions mark it at once
    body = "/tmp/race-body-%s.txt" % tag
    open(body, "w").write("race %d\n" % i)
    rc, sent, _ = root(["send", "desk", "installer", "--body-file", body])
    mid = str((sent.get("result") or {}).get("id") or (sent.get("result") or {}).get("mail_id") or "")
    (ra, oa, _), (rb, ob, _) = both(["mark", mid], ["mark", mid], ea, eb)
    report["mark"].append({"id": mid, "rc": [ra, rb], "out": [last_json(oa), last_json(ob)]})
    # hold: both take the same name; then both drop with the winner's key
    name = "race-%s-%d" % (tag, i)
    (ra, oa, _), (rb, ob, _) = both(["hold", name], ["hold", name], ea, eb)
    ja, jb = last_json(oa), last_json(ob)
    report["hold"].append({"rc": [ra, rb], "out": [ja, jb]})
    key = ""
    for j in (ja, jb):
        k = (j.get("result") or {}).get("release_key") if isinstance(j.get("result"), dict) else None
        key = key or k or j.get("release_key") or ""
    if key:
        (ra, oa, _), (rb, ob, _) = both(["drop", name, "--key", key], ["drop", name, "--key", key], ea, eb)
        report["drop"].append({"rc": [ra, rb], "out": [last_json(oa), last_json(ob)]})
    else:
        report["drop"].append({"skipped": "no key", "hold": [ja, jb]})
json.dump(report, open(os.environ.get("OUT", "/tmp/race.json"), "w"), indent=1, default=str)
print("done", ROUNDS)
