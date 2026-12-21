#!/usr/bin/env python3
"""Render the operations dashboard from a deployment profile."""
import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

TEMPLATE = Path(__file__).resolve().parent / "dashboard-templates/operations/overview.template.json"
PROFILE_FIELDS = {
    "uid", "title", "prometheus_uid", "node_jobs", "scrape_jobs", "host_label", "dashboard_groups", "tool_links",
}


def text(value, name):
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{name}에는 제어 문자가 없는 문자열이 필요합니다.")
    return value.strip()


def names(value, name, pattern=None):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{name}에는 비어 있지 않은 배열이 필요합니다.")
    result = [text(item, name) for item in value]
    if len(set(result)) != len(result) or (pattern and any(not re.fullmatch(pattern, item) for item in result)):
        raise ValueError(f"{name}에 중복되거나 형식이 잘못된 값이 있습니다.")
    return result


def link_url(value):
    url = text(value, "tool_links.url")
    if any(char.isspace() or char == "\\" for char in url):
        raise ValueError("도구 링크에는 공백과 역슬래시를 쓸 수 없습니다.")
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname and parts.username is None and parts.password is None:
        return url
    if url.startswith("/") and not url.startswith("//") and not parts.scheme and not parts.netloc:
        return url
    raise ValueError("도구 링크에는 HTTPS 주소 또는 /로 시작하는 Grafana 경로를 사용합니다.")


def navigation(profile):
    result = []
    for field in ("dashboard_groups", "tool_links"):
        entries = profile[field]
        if not isinstance(entries, list):
            raise ValueError(f"{field}는 배열이어야 합니다.")
        for item in entries:
            required = {"title", "tags"} if field == "dashboard_groups" else {"title", "url"}
            if not isinstance(item, dict) or item.keys() != required:
                raise ValueError(f"{field} 항목은 {', '.join(sorted(required))} 키를 사용합니다.")
            title = text(item["title"], field)
            if field == "dashboard_groups":
                result.append({
                    "title": title, "type": "dashboards", "tags": names(item["tags"], "tags"),
                    "asDropdown": True, "keepTime": True, "includeVars": False, "targetBlank": False,
                })
            else:
                result.append({
                    "title": title, "type": "link", "url": link_url(item["url"]),
                    "icon": "external link", "targetBlank": True, "keepTime": False, "includeVars": False,
                })
    if len({link["title"] for link in result}) != len(result):
        raise ValueError("링크 제목은 한 프로필에서 고유해야 합니다.")
    return result


def replace(value, replacements):
    if isinstance(value, str):
        return re.sub(r"__OPS_[A-Z_]+__", lambda match: replacements[match[0]], value)
    if isinstance(value, list):
        return [replace(entry, replacements) for entry in value]
    if isinstance(value, dict):
        return {key: replace(entry, replacements) for key, entry in value.items()}
    return value


def render(profile):
    if not isinstance(profile, dict) or profile.keys() != PROFILE_FIELDS:
        raise ValueError(f"프로필은 {', '.join(sorted(PROFILE_FIELDS))} 키를 사용합니다.")
    for field in ("uid", "prometheus_uid"):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", text(profile[field], field)):
            raise ValueError(f"{field}에는 영문자·숫자·밑줄·하이픈을 최대 40자 사용할 수 있습니다.")
    host_label = text(profile["host_label"], "host_label")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", host_label):
        raise ValueError("host_label은 Prometheus 라벨 이름이어야 합니다.")

    job_pattern = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    node_jobs = names(profile["node_jobs"], "node_jobs", job_pattern)
    scrape_jobs = names(profile["scrape_jobs"], "scrape_jobs", job_pattern)
    node_regex = json.dumps("|".join(re.escape(job) for job in node_jobs))
    replacements = {
        "__OPS_DATASOURCE__": profile["prometheus_uid"].strip(),
        "__OPS_NODE_REGEX__": node_regex,
        "__OPS_HOST_LABEL__": host_label,
        "__OPS_SCRAPE_JOBS__": ",".join(scrape_jobs),
    }
    dashboard = replace(json.loads(TEMPLATE.read_text(encoding="utf-8")), replacements)
    dashboard.update(uid=profile["uid"].strip(), title=text(profile["title"], "title"), links=navigation(profile))
    return json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n"


def write_dashboard(destination, content):
    if destination.exists():
        old_content = destination.read_text(encoding="utf-8")
        if old_content == content:
            return
        old_uid = json.loads(old_content).get("uid")
        if old_uid != json.loads(content)["uid"]:
            raise ValueError("출력 경로에 다른 UID의 대시보드가 있습니다.")
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(content.encode("utf-8"))
            handle.close()
            # The Grafana container can read the bind-mounted JSON as its own UID.
            temp.chmod(0o644)
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="Check the rendered file without writing it")
    args = parser.parse_args()
    try:
        rendered = render(json.loads(args.profile.read_text(encoding="utf-8")))
        if args.check:
            if args.output.read_bytes() != rendered.encode("utf-8"):
                raise ValueError("생성 파일이 프로필 및 템플릿과 일치하지 않습니다.")
        else:
            write_dashboard(args.output, rendered)
    except (OSError, ValueError) as error:
        print(f"운영 대시보드 {args.output}: {error}", file=sys.stderr)
        return 1
    print(f"운영 대시보드 확인: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
