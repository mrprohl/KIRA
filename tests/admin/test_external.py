#!/usr/bin/env python3
"""kira/scripts/external-service.py: add, list and remove an external service in a copy of bifrost.env and
bifrost.json – key and budgets land where Bifrost reads them, wrong input changes nothing. All values are invented."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "kira", "scripts", "external-service.py")


class External(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kira, self.bifrost = os.path.join(self.tmp.name, "kira"), os.path.join(self.tmp.name, "bifrost")
        os.makedirs(os.path.join(self.kira, "env"))
        os.makedirs(os.path.join(self.bifrost, "env"))
        os.makedirs(os.path.join(self.bifrost, "config"))
        with open(os.path.join(self.kira, "models.env"), "w") as fh:
            fh.write("EXTERNAL_MODELS=anthropic/model-a openai/model-b\n")
        with open(os.path.join(self.kira, "env", "setup.env"), "w") as fh:
            fh.write('LLM_API_DOMAIN="llm.example.de"\nLLM_API_ALLOWED_IPS="203.0.113.10"\n')
        self.env = os.path.join(self.bifrost, "env", "bifrost.env")
        with open(self.env, "w") as fh:
            fh.write("VK_LIBRECHAT=sk-bf-test-librechat-key")           # no line end on purpose
        os.chmod(self.env, 0o600)
        self.conf = os.path.join(self.bifrost, "config", "bifrost.json")
        with open(self.conf, "w") as fh:
            json.dump({"providers": {"anthropic": {"keys": [{"name": "anthropic-main"}]}},     # no OpenAI key
                       "governance": {"budgets": [], "virtual_keys": [{"id": "vk-librechat", "name": "librechat", "value": "env.VK_LIBRECHAT"}]}}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args):
        env = dict(os.environ, KIRA_DIR=self.kira, BIFROST_DIR=self.bifrost, KIRA_NO_START="1")
        return subprocess.run([sys.executable, "-I", SCRIPT, *args], env=env, capture_output=True, text=True)

    def state(self):
        return open(self.env).read(), json.load(open(self.conf))

    def test_add_list_remove(self):
        before = self.state()
        res = self.run_script("add", "Auto Tool", "3", "40")
        self.assertEqual(res.returncode, 0, res.stderr)
        key = re.search(r"sk-bf-[0-9a-f]{48}", res.stdout).group(0)
        self.assertIn("https://llm.example.de/v1", res.stdout)
        text, cfg = self.state()
        self.assertEqual(text, f"VK_LIBRECHAT=sk-bf-test-librechat-key\nVK_EXT_AUTO_TOOL={key}\n")
        self.assertEqual(os.stat(self.env).st_mode & 0o777, 0o600)
        gov = cfg["governance"]
        vk = gov["virtual_keys"][-1]
        self.assertEqual((vk["id"], vk["value"], vk["rate_limit_id"]), ("vk-auto-tool", "env.VK_EXT_AUTO_TOOL", "rl-auto-tool"))
        self.assertEqual([(p["provider"], p["allowed_models"]) for p in vk["provider_configs"]], [("anthropic", ["model-a"])])   # only providers with a key
        self.assertEqual([(b["reset_duration"], b["max_limit"]) for b in gov["budgets"]], [("1d", 3.0), ("1M", 40.0)])
        self.assertIn("auto-tool", self.run_script("list").stdout)
        self.assertNotIn(key, self.run_script("list").stdout)                 # the list never shows a key
        self.assertNotEqual(self.run_script("add", "auto-tool", "1", "2").returncode, 0)      # twice
        res = self.run_script("remove", "auto-tool")
        self.assertEqual(res.returncode, 0, res.stderr)
        text, cfg = self.state()
        self.assertEqual(text, before[0] + "\n")
        self.assertEqual([v["id"] for v in cfg["governance"]["virtual_keys"]], ["vk-librechat"])
        self.assertEqual(cfg["governance"]["budgets"], [])
        self.assertNotIn("rate_limits", cfg["governance"])

    def test_refuses(self):
        before = self.state()
        for args in (("add", "onyx", "1", "2"), ("add", "a b!", "1", "2"), ("add", "tool", "9", "4"), ("add", "tool", "x", "4"),
                     ("add", "tool", "1", "2", "--key", "not-a-key"), ("add", "tool", "1", "2", "--key", "sk-bf-test-librechat-key"),
                     ("remove", "librechat"), ("remove", "nothing"), ("add", "tool")):
            res = self.run_script(*args)
            self.assertNotEqual(res.returncode, 0, args)
            self.assertEqual(self.state(), before, args)

    def test_keeps_an_existing_key(self):
        res = self.run_script("add", "crm", "2", "20", "--key", "sk-bf-test-crm-key-0001")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("VK_EXT_CRM=sk-bf-test-crm-key-0001\n", self.state()[0])


if __name__ == "__main__":
    unittest.main()
