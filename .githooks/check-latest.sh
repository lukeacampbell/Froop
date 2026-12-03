#!/bin/sh
# "Start from the latest" check (root AGENTS.md, Git workflow; OPS-016).
# Fetches origin and reports whether this branch is missing commits from
# origin/main, so nobody builds on a stale copy.
#
# Usage: sh .githooks/check-latest.sh [session|prompt|pre-commit|post-checkout]
#   session        report always (start of an agent session, or by hand)
#   prompt         report only when behind; fetch at most every 10 minutes
#   pre-commit     block a commit on a branch that is behind its own upstream,
#                  or on main when main is behind origin/main
#   post-checkout  report only when behind
# Skip once with FROOP_SKIP_LATEST_CHECK=1. It never blocks when offline.

mode=${1:-session}
[ "${FROOP_SKIP_LATEST_CHECK:-0}" = "1" ] && exit 0

top=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
cd "$top" || exit 0
git_dir=$(git rev-parse --git-dir)
stamp="$git_dir/froop-last-fetch"

case "$mode" in
  prompt) max_age=600 ;;
  pre-commit|post-checkout) max_age=300 ;;
  *) max_age=0 ;;
esac

now=$(date +%s)
last=$(cat "$stamp" 2>/dev/null || echo 0)
fetch_note=""
if [ $((now - last)) -ge "$max_age" ]; then
  if GIT_TERMINAL_PROMPT=0 git fetch --quiet origin 2>/dev/null; then
    echo "$now" > "$stamp"
  else
    fetch_note="(Couldn't reach origin, so this uses the last fetch.)"
  fi
fi

git rev-parse --verify --quiet origin/main >/dev/null || exit 0
branch=$(git symbolic-ref --quiet --short HEAD 2>/dev/null || echo "")
behind_main=$(git rev-list --count HEAD..origin/main 2>/dev/null || echo 0)
upstream=$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null || echo "")
behind_up=0
if [ -n "$upstream" ] && [ "$upstream" != "origin/main" ]; then
  behind_up=$(git rev-list --count "HEAD..$upstream" 2>/dev/null || echo 0)
fi

hooks_hint=""
if [ "$(git config core.hooksPath)" != ".githooks" ]; then
  hooks_hint="Git hooks aren't on for this clone. Run once: git config core.hooksPath .githooks"
fi

if [ "$behind_main" -eq 0 ] && [ "$behind_up" -eq 0 ]; then
  if [ "$mode" = "session" ]; then
    echo "Froop: ${branch:-HEAD} is up to date with origin/main."
    [ -n "$fetch_note" ] && echo "$fetch_note"
    [ -n "$hooks_hint" ] && echo "$hooks_hint"
  fi
  exit 0
fi

report() {
  if [ "$behind_up" -gt 0 ]; then
    echo "Froop: ${branch:-HEAD} is $behind_up commit(s) behind $upstream."
  fi
  if [ "$behind_main" -gt 0 ]; then
    echo "Froop: ${branch:-HEAD} is missing $behind_main commit(s) from origin/main:"
    git log --oneline --no-decorate -10 HEAD..origin/main | sed 's/^/  /'
    echo "Files they change:"
    git diff --name-only HEAD...origin/main 2>/dev/null | head -25 | sed 's/^/  /'
  fi
  [ -n "$fetch_note" ] && echo "$fetch_note"
  echo "Bring them in before working: on main, git pull --ff-only; on a branch, git merge origin/main (or rebase)."
  echo "Reread any of these commits that touch your task, interface, or files (AGENTS.md: Start from the latest)."
  [ -n "$hooks_hint" ] && echo "$hooks_hint"
}

case "$mode" in
  pre-commit)
    if { [ "$branch" = "main" ] && [ "$behind_main" -gt 0 ]; } || [ "$behind_up" -gt 0 ]; then
      report >&2
      echo "Commit blocked. Update first, or skip once with FROOP_SKIP_LATEST_CHECK=1." >&2
      exit 1
    fi
    report >&2
    exit 0
    ;;
  *)
    report
    exit 0
    ;;
esac
