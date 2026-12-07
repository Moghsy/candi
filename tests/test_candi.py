"""Tests for candi. Integration tests use a throwaway tanki profile; they are skipped
when tanki is not installed. Run: python3 -m unittest discover -s tests
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(HERE, "..", "server", "candi_server.py")
sys.path.insert(0, os.path.dirname(SERVER))
import candi_server as cs  # noqa: E402

TANKI = shutil.which("tanki")


def card(front="What is a move?", back="Ownership transfers.<br><code>let b = a;</code>", tags="rust core"):
    return {"front": front, "back": back, "tags": tags}


class EnvCase(unittest.TestCase):
    """Isolate every test from the real Anki profile, tanki config and AnkiConnect."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved_env = dict(os.environ)
        os.environ.update({
            "CANDI_ANKI_BASE": os.path.join(self.tmp, "base"),
            "CANDI_PROFILE": "Test",
            "CANDI_TANKI_CONFIG": os.path.join(self.tmp, "tanki.toml"),
            "CANDI_RECORDS_DIR": os.path.join(self.tmp, "records"),
            "CANDI_ANKICONNECT_URL": f"http://127.0.0.1:{free_port()}",
        })
        os.environ.pop("CANDI_BACKEND", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ValidationTest(EnvCase):
    def errors(self, *cards, **kw):
        errs, warns = cs.check_cards(cs.normalise(list(cards)), **kw)
        return [e["error"] for e in errs], [w["warning"] for w in warns]

    def test_good_card_passes(self):
        self.assertEqual(self.errors(card()), ([], []))

    def test_format_rules(self):
        errs, _ = self.errors(card(front=""), card(front="a\tb"), card(front="c", back="x\ny"),
                              card(front="d", tags="Core"), card(front="e", tags="a,b"))
        joined = " | ".join(errs)
        for needle in ("front is empty", "contains a tab", "line break", "lowercase slugs"):
            self.assertIn(needle, joined)

    def test_links_and_math(self):
        errs, _ = self.errors(card(front="See [[Note]]"), card(front="x", back="[doc](http://a.b)"),
                              card(front="y", back="Area is $\\pi r^2$"), card(front="z", back="$$x$$"))
        self.assertEqual(sum("wikilink" in e for e in errs), 1)
        self.assertEqual(sum("Markdown link" in e for e in errs), 1)
        self.assertEqual(sum("$...$" in e for e in errs), 2)

    def test_dollar_in_code_and_prices_are_fine(self):
        errs, _ = self.errors(card(back="<code>echo $HOME $PATH</code>"),
                              card(front="cost", back="It costs $5 and $10 later"),
                              card(front="m", back="\\( x^2 \\) and \\[ y \\]"))
        self.assertEqual(errs, [])

    def test_readability_warnings(self):
        _, warns = self.errors(card(back="**bold** and `code`"), card(front="g", back="Vec<T> holds"),
                               card(front="h", back="<ol><li>a</li>"), card(front="i", back="x" * 1300))
        joined = " | ".join(warns)
        for needle in ("Markdown", "not HTML", "<ol>", "very long"):
            self.assertIn(needle, joined)

    def test_duplicates_and_images(self):
        errs, _ = self.errors(card(), card(back="other"))
        self.assertTrue(any("duplicate front" in e for e in errs))
        errs, _ = self.errors(card(back='<img src="/abs/x.png">'))
        self.assertTrue(any("bare filename" in e for e in errs))
        errs, _ = self.errors(card(back='<img src="missing.png">'))
        self.assertTrue(any("not in Anki's media folder" in e for e in errs))
        errs, _ = self.errors(card(back='<img src="d.png">'), media_files=["/somewhere/d.png"])
        self.assertEqual(errs, [])

    def test_file_parsing(self):
        path = os.path.join(self.tmp, "cards.txt")
        with open(path, "w") as fh:
            fh.write("#separator:tab\nFront\tBack\ttag\n\nonly\ttwo\nok2\tb\tt\n")
        cards, errs = cs.parse_file(path)
        self.assertEqual(len(cards), 2)
        self.assertIn("exactly 2 tabs", errs[0]["error"])
        self.assertEqual(errs[0]["card"], "line 4")

    def test_derive_deck(self):
        root = os.path.join(self.tmp, "vault")
        f = os.path.join(root, "CS Year 2", "COMP26120", "Week 08", "flashcards.txt")
        self.assertEqual(cs.derive_deck(f, root), "CS Year 2::COMP26120::Week 08")
        self.assertEqual(cs.derive_deck(f, root, "Uni"), "Uni::CS Year 2::COMP26120::Week 08")
        with self.assertRaises(cs.ToolError):
            cs.derive_deck("/elsewhere/x.txt", root)

    def test_save_refuses_invalid_and_imports_nothing(self):
        out = cs.tool_save_cards({"deck": "D", "cards": [card(front="bad [[link]]")]})
        self.assertFalse(out["saved"])
        self.assertFalse(os.path.exists(os.environ["CANDI_RECORDS_DIR"]))

    def test_dry_run(self):
        out = cs.tool_save_cards({"deck": "Tutor::Rust", "cards": [card()], "dry_run": True})
        self.assertTrue(out["dry_run"])
        self.assertTrue(out["record_file"].endswith("tutor-rust.txt"))


class LauncherTest(EnvCase):
    def test_template_launcher(self):
        marker = os.path.join(self.tmp, "launched")
        os.environ["CANDI_TERMINAL_CMD"] = "sh -c {cmd}"
        where = cs.launch_in_new_tab(["touch", marker])
        self.assertIn("CANDI_TERMINAL_CMD", where)
        for _ in range(50):
            if os.path.exists(marker):
                break
            time.sleep(0.05)
        self.assertTrue(os.path.exists(marker))


@unittest.skipUnless(TANKI, "tanki not installed")
class TankiIntegrationTest(EnvCase):
    def setUp(self):
        super().setUp()
        self.tanki = [TANKI, "--base", os.environ["CANDI_ANKI_BASE"], "--config",
                      os.environ["CANDI_TANKI_CONFIG"]]
        os.makedirs(os.environ["CANDI_ANKI_BASE"])
        subprocess.run(self.tanki + ["profiles", "create", "Test"], check=True, capture_output=True)
        self.image = os.path.join(self.tmp, "diagram.png")
        with open(self.image, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\nfake")

    def notes_in(self, deck):
        out = subprocess.run(self.tanki + ["--profile", "Test", "--json", "search", f'"deck:{deck}"'],
                             check=True, capture_output=True, text=True).stdout
        return json.loads(out)

    def test_import_via_tanki_cli(self):
        cards = [card(), card(front="Why borrow?", back='<ol><li>no move</li></ol><img src="diagram.png">',
                              tags="rust borrowing")]
        out = cs.tool_save_cards({"deck": "Tutor::Rust", "cards": cards, "extra_tags": "tutor",
                                  "media_files": [self.image]})
        self.assertTrue(out["saved"], out)
        self.assertEqual((out["backend"], out["added"]), ("tanki", 2))
        self.assertEqual(len(self.notes_in("Tutor::Rust")), 2)
        media = os.path.join(os.environ["CANDI_ANKI_BASE"], "Test", "collection.media", "diagram.png")
        self.assertTrue(os.path.isfile(media))
        with open(out["record_file"]) as fh:
            self.assertEqual(sum(1 for line in fh if not line.startswith("#")), 2)
        again = cs.tool_save_cards({"deck": "Tutor::Rust", "cards": cards[:1]})
        self.assertEqual(again["added"], 0)
        self.assertIn("duplicate", again["skipped"][0]["reason"])
        self.assertEqual(again["skipped"][0]["front"], "What is a move?")

    def test_import_file_with_derived_deck(self):
        root = os.path.join(self.tmp, "vault")
        os.makedirs(os.path.join(root, "Course", "Week 1"))
        path = os.path.join(root, "Course", "Week 1", "cards.txt")
        with open(path, "w") as fh:
            fh.write("Q1\tA1\tweek-1\nQ2\tA2<br>more\tweek-1 core\n")
        out = cs.tool_save_cards({"file": path, "vault_root": root})
        self.assertEqual((out["deck"], out["added"], out["record_file"]), ("Course::Week 1", 2, None))

    def test_import_via_ankiconnect_while_locked(self):
        port = os.environ["CANDI_ANKICONNECT_URL"].rsplit(":", 1)[1]
        server = subprocess.Popen(self.tanki + ["--profile", "Test", "serve", "--bind", f"127.0.0.1:{port}"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if cs.AnkiConnect().reachable():
                    break
                time.sleep(0.05)
            self.assertEqual(cs.tool_anki_status({})["save_via"], "ankiconnect")
            out = cs.tool_save_cards({"deck": "Tutor::Live", "cards": [card(), card(front="Q2")],
                                      "media_files": [self.image]})
            self.assertEqual((out["backend"], out["added"]), ("ankiconnect", 2))
            dup = cs.tool_save_cards({"deck": "Tutor::Live", "cards": [card()]})
            self.assertEqual(dup["added"], 0)
            self.assertIn("duplicate", dup["skipped"][0]["reason"])
            # The collection is locked, so the CLI path must explain itself.
            os.environ["CANDI_BACKEND"] = "tanki"
            with self.assertRaises(cs.ToolError) as ctx:
                cs.tool_save_cards({"deck": "Tutor::Live", "cards": [card(front="Q3")]})
            self.assertIn("in_tui", str(ctx.exception))
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


class McpTest(EnvCase):
    def test_stdio_roundtrip(self):
        proc = subprocess.Popen([sys.executable, SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                text=True)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "validate_cards", "arguments": {"cards": [card(front="[[x]]")]}}}]
        out, _ = proc.communicate("\n".join(json.dumps(m) for m in msgs) + "\n", timeout=10)
        replies = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(len(replies), 3)
        names = {t["name"] for t in replies[1]["result"]["tools"]}
        self.assertEqual(names, {"validate_cards", "save_cards", "open_tanki", "anki_status"})
        result = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertFalse(result["valid"])


if __name__ == "__main__":
    unittest.main()
