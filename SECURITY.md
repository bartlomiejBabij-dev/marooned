# Security

`marooned` opens every git repository on a disk, including those that nobody has ever read, and it
handles files with secrets. Please report it if you find a way to make it

- run a program that a repository brings along,
- use the network without `--online`,
- write anywhere but to the folder that was given to `rescue` or `restore`,
- save a secret without `--secrets`, or print a password,
- call a clone safe to delete although it holds the only copy of something.

Use [Report a
vulnerability](https://github.com/bartlomiejBabij-dev/marooned/security/advisories/new) instead of a
public issue. A small repository that shows the problem, or the commands that make one, helps a lot.

Fixes go into the latest release.
