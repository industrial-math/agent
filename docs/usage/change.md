# change

`@IMGAgent change` carries out a task in the folders you name, like [update](update.md), but it may also add new files and delete files there. IMGAgent opens a pull request with the result. Folders named after `with` are only read, to check facts against.

## What it is for

Use `change` when a task needs files to appear or go away, not only edits:

- `change docs with src` and "add a page on deployment and link it from the index and the nav"
- `change examples` and "drop the examples for the old API"
- `change src/pkg` and "split `io.py` into `read.py` and `write.py`"

For edits to existing files only, [update](update.md) is the safer choice, since it cannot add or remove anything. To rebuild a whole Zensical site from the code, use [make docs](make-docs.md). To ask a question without changing anything, use [ask](ask.md).

## Writing the command

```
@IMGAgent change docs with src
add a page on deployment and link it from the index and the nav
```

The command is written exactly like `update`: the targets first, then optionally `with` and the context, then the task on the same line or below. See [update](update.md#writing-the-command) and [Commands](index.md) for the rules on paths.

| Command | Reads | May edit | May add and delete |
|---|---|---|---|
| `change docs` | `docs` and the top-level files | files in `docs` and at the top level | files in `docs` |
| `change docs with src` | `docs`, the top-level files and `src` | files in `docs` and at the top level | files in `docs` |
| `change src,tests` | `src`, `tests` and the top-level files | files in those and at the top level | files in `src` and `tests` |

Top-level files (such as `README.md` or `zensical.toml`) are read and may be edited, but never added or deleted. Files under `.github/workflows/` are never changed. A rename or move is a new file plus a deleted one.

## What happens

Everything works as for [update](update.md#what-happens), with these differences:

1. **Plan.** The plan lists each file with an action: `edit`, `create` or `delete`.
    - `create` must name a new path inside a target folder: a plain relative path (no `..`, no `.git`, no glob or other unusual characters), not under `.github/workflows/`, not through a symlink, and not under an existing file. A `create` for a file that already exists becomes an `edit`. Any other `create` is skipped and listed as **skipped** in the summary.
    - `delete` may only name a file Claude was shown inside a target folder. Top-level files, `with` files and workflows are never deleted.
2. **Write.** Deleted files are removed. Each new file gets one call that returns its whole text. Edits work as in `update`: find-and-replace edits per file, up to four files at a time.
3. **Commit.** IMGAgent commits the modified tracked files under the targets and at the top level, plus the files added or deleted under the targets. Anything else the script left in the clone stays out of the pull request and is logged as `leaving out changes outside its scope`.

Without a task, IMGAgent asks for one, for example `@IMGAgent change docs add a page on deployment`.

## The pull request

| | |
|---|---|
| Branch | `<slug>/change-<targets>-<random hex>`, with `<targets>` formed as for `update` |
| Title | `<targets>: <task>`, the task shortened to 60 characters |
| Body | `Task:` and the task, the summary of the script, and a note that Claude could edit files in the targets and at the top level, and add or delete files in the targets |

The summary lists files as added, deleted or edited, each with its reason, and marks anything that was skipped. The commit author, the AI declaration and the assignment to the requester are described on [Pull requests](pull-requests.md).

## Models and running locally

`change` uses the same script and settings as `update`: `scripts/repo/update.py` with `MODE=change`, `WRITER_MODEL` (default `claude-opus-5-5`) and `WRITER_EFFORT` (default `medium`).

```bash
MODE=change TARGETS=docs CONTEXT=src python path/to/imgagent/scripts/repo/update.py "add a page on deployment"
```

The other variables are listed on [update](update.md#running-the-script-locally). Run by hand, the script creates and deletes files in the working tree; review the result with `git status` and `git diff`.
