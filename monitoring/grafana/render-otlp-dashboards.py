#!/usr/bin/env python3
"""Render the file-provisioned dashboards for an OTLP backend and its logs."""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "dashboard-templates" / "otlp-docker"
TOKENS = re.compile(r"__OTLP_[A-Z_]+__")
FIELDS = {
    "project",
    "folder",
    "title",
    "navigation_title",
    "prometheus_job",
    "default_environment",
    "backend_container_regex",
    "nginx_server_name_regex",
}


def read_profile(path):
    profile = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(profile, dict) or profile.keys() != FIELDS:
        raise ValueError(f"프로필 키는 {', '.join(sorted(FIELDS))}를 사용합니다.")
    for name, value in profile.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name}에 비어 있지 않은 문자열이 필요합니다.")
        if any(ord(char) < 32 for char in value) or TOKENS.search(value):
            raise ValueError(f"{name}에 제어 문자나 템플릿 자리표시자를 쓸 수 없습니다.")
    patterns = {
        "project": r"[a-z0-9][a-z0-9-]*",
        "folder": r"[A-Za-z0-9][A-Za-z0-9-]*",
        "prometheus_job": r"[A-Za-z0-9][A-Za-z0-9_.-]*",
        "default_environment": r"[A-Za-z0-9][A-Za-z0-9_.-]*",
    }
    for field, pattern in patterns.items():
        if not re.fullmatch(pattern, profile[field]):
            raise ValueError(f"{field}는 {pattern} 형식이어야 합니다.")
    for field in ("backend_container_regex", "nginx_server_name_regex"):
        re.compile(profile[field])
    if "`" in profile["nginx_server_name_regex"]:
        raise ValueError("nginx_server_name_regex에 LogQL 백틱을 쓸 수 없습니다.")
    return profile


def replace_tokens(value, replacements):
    if isinstance(value, str):
        return TOKENS.sub(lambda match: replacements[match[0]], value)
    if isinstance(value, list):
        return [replace_tokens(entry, replacements) for entry in value]
    if isinstance(value, dict):
        return {key: replace_tokens(entry, replacements) for key, entry in value.items()}
    return value


def render(profile):
    replacements = {
        f"__OTLP_{key.upper()}__": value for key, value in profile.items()
    }
    # Container regex is inside a double-quoted LogQL matcher. Nginx uses a raw
    # LogQL string, so its regex keeps the original backslashes.
    replacements["__OTLP_METRIC_GUIDE__"] = (
        TEMPLATES.parent / "metrics-guide.md"
    ).read_text(encoding="utf-8").strip()
    replacements["__OTLP_BACKEND_CONTAINER_REGEX__"] = json.dumps(
        profile["backend_container_regex"], ensure_ascii=False
    )[1:-1]
    rendered = {}
    uids = set()
    for template in sorted(TEMPLATES.glob("*.template.json")):
        dashboard = replace_tokens(
            json.loads(template.read_text(encoding="utf-8")), replacements
        )
        if dashboard["uid"] in uids or len(dashboard["uid"]) > 40:
            raise ValueError(f"중복되거나 40자를 넘는 Grafana UID입니다: {dashboard['uid']}")
        uids.add(dashboard["uid"])
        filename = template.name.removesuffix(".template.json") + ".json"
        rendered[filename] = dashboard
    if not rendered:
        raise ValueError(f"렌더링할 템플릿이 없습니다: {TEMPLATES}")
    return rendered


def validate_destinations(root, folder, rendered):
    owners = {dashboard["uid"]: folder / name for name, dashboard in rendered.items()}
    if folder.is_symlink():
        raise ValueError(f"대상 폴더는 심볼릭 링크를 사용할 수 없습니다: {folder}")
    for file in sorted(root.glob("*/*.json")):
        existing_uid = json.loads(file.read_text(encoding="utf-8")).get("uid")
        if existing_uid in owners and file != owners[existing_uid]:
            raise ValueError(f"다른 파일에 같은 Grafana UID가 있습니다: {file}")
    for name, dashboard in rendered.items():
        file = folder / name
        if file.is_symlink():
            raise ValueError(f"대상 파일은 심볼릭 링크를 사용할 수 없습니다: {file}")
        if file.exists():
            existing = json.loads(file.read_text(encoding="utf-8"))
            if existing.get("uid") != dashboard["uid"]:
                raise ValueError(f"다른 대시보드를 덮어쓸 수 없습니다: {file}")


def main():
    parser = argparse.ArgumentParser(description="OTLP 백엔드 Grafana 대시보드를 렌더링합니다.")
    parser.add_argument("profile", type=Path)
    parser.add_argument("--output-root", type=Path, default=HERE / "dashboards")
    parser.add_argument("--check", action="store_true", help="생성 결과와 비교만 합니다.")
    args = parser.parse_args()
    try:
        profile = read_profile(args.profile)
        folder = args.output_root / profile["folder"]
        rendered = render(profile)
        validate_destinations(args.output_root, folder, rendered)
        if not args.check:
            folder.mkdir(parents=True, exist_ok=True)
        mismatches = []
        for name, dashboard in rendered.items():
            path = folder / name
            text = json.dumps(dashboard, ensure_ascii=False, indent=2) + "\n"
            if args.check:
                if not path.is_file() or path.read_text(encoding="utf-8") != text:
                    mismatches.append(name)
            else:
                path.write_text(text, encoding="utf-8", newline="\n")
        if mismatches:
            raise ValueError(f"재렌더링이 필요한 파일: {', '.join(mismatches)}")
        print(f"{len(rendered)}개 대시보드 {'일치' if args.check else '생성'}: {folder}")
    except (OSError, ValueError, KeyError, re.error) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
