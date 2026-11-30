# git-worktree-add

`git-worktree-add` is an early research prototype that wraps `git worktree add` and deduplicates unchanged tracked files in the new worktree on Linux reflink filesystems (such as XFS with reflink enabled and Btrfs).

## How it works

1. Runs `git worktree add` with all arguments unchanged.
2. Detects the newly registered worktree and existing worktrees on the same filesystem.
3. For each tracked file in the new worktree, asks the Linux kernel (`FIDEDUPERANGE`) to share physical blocks with the matching file in an existing worktree when both files have identical bytes.

Deduplication happens in the kernel under inode locks, preserves timestamps, keeps every worktree fully independent on write, and requires no separate baseline cache directory. When the filesystem does not support reflinks, the command still succeeds as a plain `git worktree add`.

## Install and usage

```bash
pip install .
```

Use it in place of `git worktree add` (Git also exposes it as `git worktree-add`):

```bash
git-worktree-add ../wt-feat -b feat/example main
git worktree-add ../wt-fix origin/main
```

Deduplicate an existing worktree against the repository's other worktrees on the same filesystem:

```bash
git-worktree-add --dedupe-only ../wt-feat
```

Set `GIT_WORKTREE_ADD_VERBOSE=1` to print a deduplication summary to stderr.

## License

Apache License 2.0. See [LICENSE](LICENSE).
