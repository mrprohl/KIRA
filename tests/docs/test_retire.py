"""Retiring an agent in the document sync: Onyx documents, mirror and state are removed (docs/app/kiradocs/sync.py)."""
import json, os, sys, tempfile
d = tempfile.mkdtemp()
os.environ["KIRA_DOCS_AGENTS"] = os.path.join(d, "agents.json")
os.environ["DATA_DIR"] = d
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "docs", "app"))
from kiradocs import sync
os.makedirs(sync.MIRROR, exist_ok=True)
class FakeOnyx:
    key = "k"; deleted = []
    def delete(self, did): self.deleted.append(did)
s = sync.Syncer.__new__(sync.Syncer)
s.state = sync.State(os.path.join(d, "state.db")); s.onyx = FakeOnyx()
for a in ("writing", "old"):
    s.state.set_cc_pair(a, 1)
    s.state.put_file(a, "x.pdf", 1, 1, "sha", f"kira-{a}-" + "0"*24, "text", 1)
    os.makedirs(os.path.join(sync.MIRROR, a), exist_ok=True); open(os.path.join(sync.MIRROR, a, "x.pdf"), "w").close()
    open(os.path.join(sync.MIRROR, f"{a}.index.json"), "w").write("{}")
# unreadable config: nothing removed
active = set()
assert not sync.agents_file_ok()
json.dump({"agents": {"writing": {"docs": True}}}, open(os.environ["KIRA_DOCS_AGENTS"], "w"))
assert sync.agents_file_ok()
gone = sorted(s.state.agents_known() - {"writing"})
assert gone == ["old"], gone
assert s.retire("old") == 1
assert FakeOnyx.deleted == ["kira-old-" + "0"*24]
assert not os.path.exists(os.path.join(sync.MIRROR, "old")) and not os.path.exists(os.path.join(sync.MIRROR, "old.index.json"))
assert s.state.agents_known() == {"writing"}
assert os.path.exists(os.path.join(sync.MIRROR, "writing", "x.pdf"))
print("retire ok")
