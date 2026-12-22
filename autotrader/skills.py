"""Runs the trader-* skill scripts as subprocesses and reads their --json output."""

import json
import os
import subprocess
import sys

SKILLS = {
    "scanner": ("trader-scanner", "scan.py"),
    "news": ("trader-news", "news.py"),
    "entry": ("trader-entry", "entry.py"),
    "exit": ("trader-exit", "exit.py"),
    "timemachine": ("trader-timemachine", "timemachine.py"),
    "budget": ("trader-budget", "size.py"),
    "risk": ("trader-risk", "check.py"),
}


class SkillResult:
    def __init__(self, code, data, out, err):
        self.code, self.data, self.out, self.err = code, data, out, err

    @property
    def error(self):
        text = (self.err or "").strip() or (self.out or "").strip()
        return text.splitlines()[-1] if text else "exit code %s" % self.code


class SkillRunner:
    """run(name, args) runs .claude/skills/<folder>/<script> with cwd = the project root,
    so every skill reads and writes the same trader/ folder.

    extra_args: {name: [args]} or a function(name, args) -> [args], appended to every call
    (tests use --offline/--now)."""

    def __init__(self, root, timeout=240, extra_args=None, python=None, skills_root=None):
        self.root = os.path.abspath(root)
        self.skills_root = os.path.abspath(skills_root or root)
        self.timeout = timeout
        self.extra = extra_args or {}
        self.python = python or sys.executable

    def script(self, name):
        folder, script = SKILLS[name]
        return os.path.join(self.skills_root, ".claude", "skills", folder, script)

    def run(self, name, args, want_json=True, timeout=None):
        extra = self.extra(name, list(args)) if callable(self.extra) else self.extra.get(name, [])
        cmd = [self.python, self.script(name)] + list(args) + list(extra)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            p = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True, timeout=timeout or self.timeout,
                               encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return SkillResult(124, None, "", "%s timed out after %ss" % (name, timeout or self.timeout))
        data = None
        if want_json and p.stdout.strip():
            try:
                data = json.loads(p.stdout)
            except ValueError:
                data = None
        return SkillResult(p.returncode, data, p.stdout, p.stderr)
