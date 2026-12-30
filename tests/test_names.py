import os
import unittest
from unittest import mock

from marooned import names


class NamesTest(unittest.TestCase):
    def check(self, function, yes, no):
        for name in yes.split():
            with self.subTest(name=name, expected=True):
                self.assertTrue(function(name))
        for name in no.split():
            with self.subTest(name=name, expected=False):
                self.assertFalse(function(name))

    def test_precious(self):
        self.check(
            names.is_precious,
            yes=".env .env.local api/.env.production prod.env .envrc db.sqlite3 server.pem"
            " config/master.key terraform.tfvars prod.tfstate wp-config.php ID_RSA .npmrc"
            " settings.local.yml secrets/ api/certs/ instance/ appsettings.Local.json",
            no=".env.example .env.sample .env.template .envelope environment.py notes.txt data/"
            " node_modules/ Thumbs.db .tool/settings.local.json keys.py",
        )

    def test_harmless(self):
        self.check(
            names.is_harmless,
            yes="node_modules/ web/node_modules/ dist/ dist/notes.txt target/ bin/ .idea/ app.log"
            " error.log.1 lib.so.6 pkg.egg-info/ vendor/ .DS_Store tags package-lock.json"
            " .tool/settings.local.json cmake-build-debug/ main.pyc",
            no="data/ notes.txt results.csv models/ dump.sql todo.md config.yml",
        )

    def test_litter(self):
        self.check(
            names.is_litter,
            yes=".DS_Store src/.DS_Store main.py~ .main.py.swp node_modules/x/index.js"
            " .yarn/cache/x.zip .venv/bin/python",
            no="main.py .yarn/patches/x.patch .cargo/config.toml dist/app.js go/pkg.go",
        )

    def test_junk_that_depends_on_the_folder_around_it(self):
        self.assertTrue(names.is_junk("pkg", "go"))
        self.assertFalse(names.is_junk("pkg", "api"))
        self.assertTrue(names.is_junk("libraries", "Arduino"))
        self.assertTrue(names.is_junk("x86_64-pc-linux-gnu-library"))

    def test_bin_is_only_build_output_next_to_obj(self):
        self.assertFalse(names.is_build_output("bin", ["bin", "src"]))
        self.assertTrue(names.is_build_output("bin", ["bin", "obj"]))
        self.assertTrue(names.is_build_output("dist", ["dist"]))

    def test_kinds_of_files(self):
        self.check(names.is_project_file, "package.json App.csproj Makefile", "main.py README.md")
        self.check(names.is_code_file, "main.py Main.JAVA x.ipynb", "README.md index.html x.txt")
        self.check(names.is_source_file, "main.py README.md index.html", "data.csv photo.jpg")

    def test_synced(self):
        home = os.path.join(os.sep, "home", "ada")
        with mock.patch.dict(os.environ, HOME=home, USERPROFILE=home):
            for path, expected in (
                ("Dropbox", True),
                ("Dropbox/git/api.git", True),
                ("Dropbox (Personal)", True),
                ("OneDrive - Contoso", True),
                ("Library/CloudStorage/GoogleDrive-ada/x", True),
                ("code/Dropbox", False),
                ("Boxes", False),
                ("Synced", False),
            ):
                with self.subTest(path=path):
                    full = os.path.join(home, *path.split("/"))
                    self.assertEqual(names.is_synced(full), expected)
            self.assertFalse(names.is_synced(home))
            self.assertFalse(names.is_synced(os.path.join(os.sep, "Dropbox")))
