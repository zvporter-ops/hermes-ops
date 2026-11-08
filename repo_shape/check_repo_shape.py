#!/usr/bin/env python3
"""Repo-shape janitor: hard errors on file size + directory file count.
Exit 1 with imperative messages — this is the agent's feedback channel.
Usage: python3 scripts/check_repo_shape.py [root]"""
import os, sys, fnmatch

CODE_EXT = {'.ts','.tsx','.js','.jsx','.mjs','.py','.go','.rs','.java','.kt','.rb','.php','.cs','.swift','.svelte','.vue'}
SKIP_DIRS = {'.git','node_modules','dist','build','.next','out','target','__pycache__','.venv','venv','vendor','coverage','.turbo','.pytest_cache'}
MAX_LINES = 300          # per file (exclude blank/comment-only lines)
MAX_FILES_PER_DIR = 20  # direct code files
EXEMPT_NAMES = {'__init__.py','main.go','mod.go','tests.py','conftest.py'}
# grandfather list: existing violators until a refactor pass clears them
GRANDFATHERED_FILES = set()
GRANDFATHERED_DIRS = set()

def check(root):
    errs = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith('.')]
        rel = os.path.relpath(dirpath, root)
        code_files = [f for f in files if os.path.splitext(f)[1].lower() in CODE_EXT]
        # rule 2: too many direct files
        if len(code_files) > MAX_FILES_PER_DIR and rel not in GRANDFATHERED_DIRS:
            errs.append(f"{rel}/: {len(code_files)} files (limit {MAX_FILES_PER_DIR}). "
                        f"SPLIT into subdirectories by feature, do not just delete files. "
                        f"Update or create {rel}/AGENTS.md afterwards.")
        # rule 1: file too long
        for f in code_files:
            p = os.path.join(dirpath, f)
            if os.path.relpath(p, root) in GRANDFATHERED_FILES: continue
            try:
                with open(p, encoding='utf-8', errors='replace') as handle:
                    lines = handle.read().splitlines()
            except OSError:
                continue
            real = sum(1 for ln in lines if ln.strip() and not ln.strip().startswith(('//','#','/*','*','--')))
            if real > MAX_LINES:
                errs.append(f"{os.path.relpath(p, root)}: {real} code lines (limit {MAX_LINES}). "
                            f"SPLIT at a natural boundary (~line {MAX_LINES}). "
                            f"See the AGENTS.md in that directory for the module's boundaries.")
    return errs

if __name__ == '__main__':
    root = sys.argv[1] if len(sys.argv) > 1 else '.'
    errs = check(root)
    if errs:
        print(f"REPO-SHAPE ERRORS ({len(errs)}):", file=sys.stderr)
        for e in errs: print("  " + e, file=sys.stderr)
        sys.exit(1)
    print("repo shape ok")
