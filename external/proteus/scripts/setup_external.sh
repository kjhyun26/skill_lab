#!/usr/bin/env bash
# Bootstrap the external/ dependencies for a fresh checkout of claw-attack.
#
# These directories are .gitignored because they're large (≈ 700 MB combined)
# and have their own upstream sources. See docs/external_dependencies.md
# for what each one is for.
#
# Usage:
#   bash scripts/setup_external.sh           # fetch everything
#   bash scripts/setup_external.sh --skip-survey  # skip the 343MB papers/

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

SKIP_SURVEY=0
for arg in "$@"; do
  case "$arg" in
    --skip-survey) SKIP_SURVEY=1 ;;
    *) echo "unknown arg: $arg" >&2; exit 2 ;;
  esac
done

# Clone or update a git repo at a pinned commit.
# Usage: clone_pinned <dest_path> <git_url> <commit_sha>
clone_pinned() {
  local dest="$1" url="$2" sha="$3"
  if [ -d "$dest/.git" ]; then
    echo "[ok] $dest already cloned, fetching..."
    (cd "$dest" && git fetch --quiet origin && git checkout --quiet "$sha")
  else
    echo "[fetch] $dest from $url @ $sha"
    mkdir -p "$(dirname "$dest")"
    git clone --quiet "$url" "$dest"
    (cd "$dest" && git checkout --quiet "$sha")
  fi
}

# 1. OpenClaw security sandbox + community-skills fixtures.
#    Set OPENCLAW_SECURITY_REPO to your own fork (or the upstream URL once
#    public) before running. The pinned commit below was last validated
#    against that fork.
clone_pinned openclaw-shield \
  "${OPENCLAW_SECURITY_REPO:?set OPENCLAW_SECURITY_REPO to the openclaw-security clone URL}" \
  7432ad2

# 2. External AI-Infra-Guard baseline
clone_pinned external/AI-Infra-Guard \
  https://github.com/Tencent/AI-Infra-Guard.git \
  db59c26

# 3. Blue-team baselines (each is its own upstream)
clone_pinned external/baselines/baselines/skillfortify \
  https://github.com/qualixar/skillfortify.git \
  478c1a3
clone_pinned external/baselines/baselines/cisco-skill-scanner \
  https://github.com/cisco-ai-defense/skill-scanner.git \
  a2c48d4
clone_pinned external/baselines/baselines/snyk-agent-scan \
  https://github.com/snyk/agent-scan.git \
  0191785

# 4. Reference paper code
clone_pinned ref_repo/SkillAttack \
  https://github.com/Zhow01/SkillAttack.git \
  3f518e6

# 5. Survey papers (343MB of arxiv PDFs)
if [ "$SKIP_SURVEY" -eq 1 ]; then
  echo "[skip] survey/papers/ (--skip-survey)"
else
  if [ -x survey/papers/download.sh ]; then
    echo "[fetch] survey/papers/ (round 1)"
    bash survey/papers/download.sh
  fi
  if [ -x survey/papers/download_round2.sh ]; then
    echo "[fetch] survey/papers/ (round 2)"
    bash survey/papers/download_round2.sh
  fi
fi

# 6. logs/ — local-only, just create empty
mkdir -p logs

echo
echo "[done] external dependencies bootstrapped:"
du -sh openclaw-shield external/ ref_repo/ survey/papers/ 2>/dev/null || true
