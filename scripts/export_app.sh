#!/usr/bin/env bash
# Copy this project into a cortensor/community-projects checkout as
# apps/clearance-minion/ (tracked files only; no virtualenvs, caches or video).
#
#   scripts/export_app.sh ../community-projects
set -euo pipefail
dest_repo="${1:?usage: scripts/export_app.sh <path to community-projects checkout>}"
cd "$(dirname "$0")/.."
dest="$dest_repo/apps/clearance-minion"
[ -d "$dest_repo/apps" ] || { echo "$dest_repo does not look like community-projects (no apps/)" >&2; exit 1; }
rm -rf "$dest" && mkdir -p "$dest"
git ls-files -z | grep -zv -e '\.mp4$' -e '\.cast$' | while IFS= read -r -d '' f; do
  mkdir -p "$dest/$(dirname "$f")" && cp -p "$f" "$dest/$f"
done
cp LICENSE "$dest/LICENSE.md"   # the repo template names it LICENSE.md
echo "copied $(git ls-files | grep -cv -e '\.mp4$' -e '\.cast$') files to $dest"
