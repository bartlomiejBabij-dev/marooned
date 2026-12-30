import os
import unittest
from unittest import mock

from marooned.git import Config, Git, Setting
from marooned.remotes import (
    _PLAIN_SSH,
    ask,
    is_off_machine,
    on_network_share,
    read_refspecs,
    read_remotes,
    without_password,
)
from tests.world import WorldTest


class AddressTest(unittest.TestCase):
    def test_off_machine(self):
        for url in (
            "https://github.com/ada/api.git",
            "git@github.com:ada/api.git",
            "github.com:ada/api.git",
            "ssh://git@host:2222/srv/api",
            "git://host/api",
            "me@[2001:db8::1]:api.git",
            "codecommit::eu-west-1://api",
            "file://nas/share/api.git",
            "//nas/share/api.git",
            "\\\\nas\\share\\api.git",
            "/Volumes/Backup/api.git",
            "/media/ada/usb/api.git",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_off_machine(url))

    def test_on_this_machine(self):
        for url in (
            "",
            ".",
            "../api",
            "/srv/git/api.git",
            "file:///srv/git/api.git",
            "file://localhost/srv/git/api.git",
            "ssh://localhost/srv/api",
            "http://127.0.0.1:3000/ada/api",
            "git@localhost:api.git",
            "C:\\code\\api",
            "C:/code/api",
            "//wsl$/Ubuntu/home/ada/api",
            "\\\\wsl.localhost\\Ubuntu\\home\\ada\\api",
            "http://[broken",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_off_machine(url))

    def test_passwords_are_removed(self):
        for url, expected in (
            ("https://ada:token@host/api.git", "https://host/api.git"),
            ("https://token@host/api.git", "https://host/api.git"),
            ("HTTP://a:p@ss@host/api", "HTTP://host/api"),
            ("https://host/some@name.git", "https://host/some@name.git"),
            ("ssh://git@host/api.git", "ssh://git@host/api.git"),
            ("git@host:api.git", "git@host:api.git"),
        ):
            with self.subTest(url=url):
                self.assertEqual(without_password(url), expected)

    def test_ssh_commands_that_may_run(self):
        for command, expected in (
            ("ssh -i ~/.ssh/work_key", True),
            ("ssh -i ~/.ssh/work_key -o IdentitiesOnly=yes", True),
            ("ssh -p 2222 -4", True),
            ("ssh -F ./evil", False),
            ("ssh -o ProxyCommand=evil", False),
            ("ssh -i key; evil", False),
            ("evil", False),
        ):
            with self.subTest(command=command):
                self.assertEqual(bool(_PLAIN_SSH.fullmatch(command)), expected)


class RemotesTest(WorldTest):
    def test_folder_of_a_sync_client_is_off_machine(self):
        self.assertTrue(is_off_machine(os.path.join(self.home, "Dropbox", "git", "api.git")))
        self.assertTrue(is_off_machine("~/Dropbox/git/api.git"))
        self.assertFalse(is_off_machine(os.path.join(self.home, "git", "api.git")))

    def test_network_share(self):
        mounts = os.path.join(self.base, "mounts")
        with open(mounts, "w", encoding="utf-8") as file:
            file.write(
                "/dev/sda1 / ext4 rw 0 0\nnas:/git /mnt/nas nfs4 rw 0 0\n"
                "/dev/sdb1 /mnt/nas/usb ext4 rw 0 0\n//box/x /mnt/my\\040share cifs rw 0 0\n"
                "C: /mnt/c 9p rw 0 0\n"
            )
        for path, expected in (
            ("/mnt/nas/api.git", True),
            ("/mnt/nas", True),
            ("/mnt/my share/api.git", True),
            ("/mnt/nas/usb/api.git", False),
            ("/mnt/nasty/api.git", False),
            ("/mnt/c/code/api.git", False),
            ("/srv/api.git", False),
        ):
            with self.subTest(path=path):
                self.assertEqual(on_network_share(path, mounts), expected)
        self.assertFalse(on_network_share("/mnt/nas", os.path.join(self.base, "missing")))

    def test_remote_with_two_addresses(self):
        config = Config(
            [
                Setting("local", "remote.all.url", "/srv/api.git"),
                Setting("local", "remote.all.url", "git@host:api.git"),
                Setting("local", "remote.my.fork.url", "/srv/fork.git"),
            ]
        )
        first, second = read_remotes(config)
        self.assertEqual(
            (first.name, first.url, first.off_machine), ("all", "git@host:api.git", True)
        )
        self.assertEqual((second.name, second.off_machine), ("my.fork", False))

    def test_refspecs(self):
        config = Config(
            [
                Setting("local", "remote.o.fetch", "+refs/heads/*:refs/remotes/o/*"),
                Setting("local", "remote.o.fetch", "refs/heads/main:refs/special"),
                Setting("local", "remote.o.fetch", "^refs/heads/tmp/*"),
                Setting("local", "remote.o.fetch", "refs/heads/main"),
            ]
        )
        star, one = read_refspecs(config, "o")
        self.assertEqual(star.name_on_remote("refs/remotes/o/fix/login"), "refs/heads/fix/login")
        self.assertIsNone(star.name_on_remote("refs/remotes/other/main"))
        self.assertEqual(one.name_on_remote("refs/special"), "refs/heads/main")
        self.assertIsNone(one.name_on_remote("refs/special2"))

    def test_asking_a_remote_never_asks_for_a_password(self):
        seen = {}

        def remember(args, **options):
            seen.update(options["env"])
            raise OSError("stop here")

        remote = read_remotes(Config([Setting("local", "remote.origin.url", "git@h:x")]))[0]
        with mock.patch("subprocess.run", remember):
            self.assertIsNone(ask(Git(self.home), Config([]), remote))
        self.assertEqual(seen["GIT_TERMINAL_PROMPT"], "0")
        self.assertIn("BatchMode=yes", seen["GIT_SSH_COMMAND"])
        self.assertNotIn("GIT_ALLOW_PROTOCOL", seen)
        self.assertIn("could not be started", remote.unreachable)
