"""Tidy 2.0 rulebook: migration of old notes, stale rules, proposals that change nothing until yes,
moving the rulebook to a synced folder, conflicts, comments kept, route checks, digest."""
import json, os, shutil, sys, tempfile, unittest

TMP = tempfile.mkdtemp(prefix="tidy-rules-test-")
os.environ["LOCALAPPDATA"] = os.path.join(TMP, "LocalAppData")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import tidy_server as T  # noqa: E402
TR = T.TR

OLD_NOTE = r"Software installers (.exe/.msi) go to D:\04 3D Assets & Plugins\Installers\Software"


class RulebookTest(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TR.DATA, ignore_errors=True)
        TR.DATA.mkdir(parents=True)
        T.JOBS.mkdir(parents=True, exist_ok=True)

    def test_old_notes_migrate_and_stale_path_is_flagged(self):
        TR.NOTES_FILE.write_text("# My Tidy notes\n\n- " + OLD_NOTE + "\n", encoding="utf-8")
        data, _ = TR.load()
        g = data["guidance"][0]
        self.assertEqual(g["text"], OLD_NOTE)
        self.assertEqual(g["source"], "imported")
        self.assertFalse(TR.NOTES_FILE.exists())            # moved out of the way, kept as a backup
        c = T.check_rules()
        self.assertEqual(len(c["stale"]), 1)
        self.assertIn(r"Installers\Software", c["stale"][0]["path"])
        self.assertEqual(T.list_folder(TMP)["rules_digest"]["stale_rules"], 1)

    def test_stale_rule_suggests_where_a_job_moved_the_folder(self):
        src, dst = os.path.join(TMP, "OldInstallers"), os.path.join(TMP, "Library", "Installers")
        os.makedirs(src)
        T.propose_rule("route", "add", {"match": {"ext": ["exe"]}, "to": src}, confirmed=True)
        T.move([{"from": src, "to": dst}], "moved installers")
        stale = T.check_rules()["stale"]
        self.assertEqual(stale[0]["moved_to"], dst)

    def test_proposal_without_yes_changes_nothing(self):
        TR.load()
        before = TR.rules_path().read_bytes()
        r = T.propose_rule("route", "add", {"match": {"ext": ["exe", "msi"]}, "to": r"E:\Library\Installers"})
        self.assertFalse(r["saved"])
        self.assertIn("r1", r["preview"])
        self.assertEqual(TR.rules_path().read_bytes(), before)
        self.assertFalse(TR.history_dir().exists())

    def test_saved_route_project_keywords_and_history(self):
        T.propose_rule("owner", "add", {"name": "Escena Media", "light": os.path.join(TMP, "EM")}, confirmed=True)
        T.propose_rule("client", "add", {"owner": "Escena Media", "name": "Rose", "aliases": ["Roselyn"]},
                       confirmed=True)
        T.propose_rule("project", "add", {"name": "Shadows", "owner": "Escena Media", "type": "film",
                                          "light": r"{owner}\Shadows", "keywords": ["sombras"]}, confirmed=True)
        r = T.propose_rule("keyword", "add", {"project": "shadows", "keywords": ["Golden Hour"]}, confirmed=True)
        self.assertEqual(r["status"], "saved")
        r = T.propose_rule("route", "add", {"match": {"ext": ["exe"]}, "to": r"E:\Installers"}, confirmed=True)
        data, _ = TR.load()
        p = data["projects"][0]
        self.assertEqual(list(p["keywords"]), ["sombras", "golden hour"])
        self.assertEqual(data["routes"][0]["id"], "r1")
        self.assertEqual(data["routes"][0]["source"], "told")
        self.assertEqual(len(list(TR.history_dir().glob("*.yaml"))), 5)   # a backup before every change
        self.assertEqual(TR.expand(p["light"], data, p), os.path.join(TMP, "EM") + r"\Shadows")
        d = T.tidy_info()["rules_digest"]
        self.assertIn("projects: Shadows", d["rules"])
        T.propose_rule("route", "retire", target="r1", confirmed=True)
        self.assertEqual(len(TR.load()[0]["routes"]), 0)

    def test_bad_routes_are_refused(self):
        self.assertIn("error", T.propose_rule("route", "add", {"match": {"colour": "red"}, "to": "x"}))
        self.assertIn("error", T.propose_rule("route", "add", {"match": {"ext": ["exe"]}}))
        self.assertIn("error", T.propose_rule("route", "add", {"match": {"regex": "(["}, "to": "x"}))
        self.assertIn("error", T.propose_rule("project", "add", {"name": "X", "owner": "Nobody"}))
        self.assertIn("error", T.propose_rule("thing", "add", {}))

    def test_hand_edit_since_read_is_not_overwritten(self):
        data, version = TR.load()
        with open(TR.rules_path(), "a", encoding="utf-8") as f:     # another PC / a hand edit
            f.write("# edited elsewhere\n")
        TR.apply_change(data, "guidance", "add", {"text": "x"})
        with self.assertRaises(TR.Conflict):
            TR.save(data, version, "test")

    def test_comments_survive_a_change(self):
        TR.load()
        p = TR.rules_path()
        p.write_text(p.read_text(encoding="utf-8").replace("guidance: []",
                     "guidance:  # my own lines\n  - text: Keep RED cards untouched  # important"), encoding="utf-8")
        T.propose_rule("guidance", "add", {"text": "Clear bakes once a shot is final"}, confirmed=True)
        text = p.read_text(encoding="utf-8")
        self.assertIn("# important", text)
        self.assertIn("Clear bakes once a shot is final", text)

    def test_move_rulebook_to_synced_folder_keeps_rules_and_history(self):
        T.propose_rule("guidance", "add", {"text": "one"}, confirmed=True)
        T.propose_rule("guidance", "add", {"text": "two"}, confirmed=True)
        sync = os.path.join(TMP, "Dropbox", "_Tidy")
        self.assertFalse(T.rules_location(sync)["saved"])
        r = T.rules_location(sync, confirmed=True)
        self.assertEqual(r["status"], "moved")
        self.assertEqual(str(TR.rules_dir()), sync)
        self.assertEqual([g["text"] for g in TR.load()[0]["guidance"]], ["one", "two"])
        self.assertTrue(list(TR.history_dir().glob("*.yaml")))
        # a second PC pointing at the same folder uses that rulebook
        TR.save_settings({})
        r = T.rules_location(sync, confirmed=True)
        self.assertEqual(r["status"], "using the rulebook already in that folder")
        TR.save_settings({})

    def test_conflicted_copy_is_reported(self):
        TR.load()
        (TR.rules_dir() / "tidy-rules (David's conflicted copy 2026-12-18).yaml").write_text("x", encoding="utf-8")
        self.assertEqual(len(T.check_rules()["conflicted_copies"]), 1)
        self.assertIn("warning", TR.digest())

    def test_digest_stays_short(self):
        data, v = TR.load()
        for i in range(200):
            TR.apply_change(data, "guidance", "add", {"text": f"rule number {i} " + "x" * 30})
        TR.save(data, v, "many")
        d = TR.digest()
        self.assertLessEqual(sum(len(x) for x in d["rules"]), TR.DIGEST_MAX + 40)
        self.assertTrue(d["rules"][-1].startswith("..."))


if __name__ == "__main__":
    unittest.main()
