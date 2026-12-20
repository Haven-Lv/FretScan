"""Extract release notes for a version tag from CHANGELOG.md with git log fallback."""

import argparse
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def extract_changelog_section(text: str, version: str) -> str | None:
    bare = version.lstrip("vV")
    pattern = re.compile(
        rf"^##\s+\[?v?{re.escape(bare)}\]?(?:\s+.*)?$",
        re.IGNORECASE | re.MULTILINE,
    )
    match = pattern.search(text)
    if not match:
        return None
    start = match.end()
    nxt = re.search(r"^##\s+", text[start:], re.MULTILINE)
    body = text[start : start + nxt.start()] if nxt else text[start:]
    body = re.sub(r"\n+---\s*$", "", body.strip()).strip()
    return body or None


def find_previous_tag(version: str, cwd: Path = ROOT) -> str | None:
    ref = f"{version}^"
    for target in (ref, "HEAD"):
        res = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0", target],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if res.returncode == 0:
            tag = res.stdout.strip()
            if tag and tag != version:
                return tag
    return None


def fallback_notes_from_git(
    version: str, prev_tag: str | None, cwd: Path = ROOT
) -> str:
    tag_exists = (
        subprocess.run(
            ["git", "rev-parse", "--verify", f"refs/tags/{version}"],
            cwd=cwd,
            capture_output=True,
        ).returncode
        == 0
    )
    end_ref = version if tag_exists else "HEAD"
    rev_range = f"{prev_tag}..{end_ref}" if prev_tag else end_ref
    res = subprocess.run(
        ["git", "log", rev_range, "--no-merges", "--pretty=format:%s"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    subjects = [
        line.strip()
        for line in (res.stdout or "").splitlines()
        if line.strip()
    ]
    filtered = [
        s for s in subjects if not re.match(r"^chore:\s*bump version\b", s, re.I)
    ]
    subjects = filtered or subjects
    if not subjects:
        return "本次发布包含经自动化冒烟测试验证的 FretScan Skill 打包产物。"

    feats, fixes, others = [], [], []
    for subj in subjects:
        if re.match(r"^feat(\(.+\))?!?:", subj, re.I):
            feats.append(subj)
        elif re.match(r"^fix(\(.+\))?!?:", subj, re.I):
            fixes.append(subj)
        else:
            others.append(subj)

    sections = []
    for title, items in (
        ("### 新特性", feats),
        ("### 问题修复", fixes),
        ("### 其他变更", others),
    ):
        if items:
            sections.append(title + "\n" + "\n".join(f"- {item}" for item in items))
    return "\n\n".join(sections)


def build_release_notes(
    version: str,
    *,
    changelog_path: Path = ROOT / "CHANGELOG.md",
    repo: str | None = None,
    cwd: Path = ROOT,
) -> str:
    body = None
    if changelog_path.is_file():
        body = extract_changelog_section(
            changelog_path.read_text(encoding="utf-8-sig"), version
        )
    prev_tag = find_previous_tag(version, cwd=cwd)
    if not body:
        body = fallback_notes_from_git(version, prev_tag, cwd=cwd)
    if repo and prev_tag:
        body += f"\n\n**完整变更对比**：https://github.com/{repo}/compare/{prev_tag}...{version}"
    return body + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="版本标签，例如 v0.8.1")
    parser.add_argument("--changelog", type=Path, default=ROOT / "CHANGELOG.md")
    parser.add_argument("--repo", help="GitHub 仓库名，例如 Haven-Lv/FretScan")
    parser.add_argument("--output", type=Path, help="输出 Markdown 文件路径")
    args = parser.parse_args()
    notes = build_release_notes(
        args.version, changelog_path=args.changelog, repo=args.repo
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(notes, encoding="utf-8")
    else:
        print(notes, end="")


if __name__ == "__main__":
    main()
