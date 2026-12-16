#!/usr/bin/env python3
"""Read a rendered manifest on stdin, add --num-gpu-blocks-override <N> after --enforce-eager, print to stdout.

Used by deploy_engines.sh when KV_BLOCKS is set. A small, fixed KV cache makes the cache fill up, so routing
and LMCache effects become visible. N blocks x 16 tokens = KV capacity per replica in tokens.
"""
import os, re, sys

blocks = os.environ.get("KV_BLOCKS", "")
if not blocks.isdigit() or int(blocks) < 1:
    sys.exit("KV_BLOCKS must be a positive integer")
text = sys.stdin.read()
pattern = re.compile(r"^(?P<i>[ \t]*)- --enforce-eager[ \t]*$", re.M)
new, n = pattern.subn(lambda m: f"{m['i']}- --enforce-eager\n{m['i']}- --num-gpu-blocks-override\n{m['i']}- \"{blocks}\"", text)
if n != 1:
    sys.exit(f"expected exactly one '--enforce-eager' arg in the manifest, found {n}")
sys.stdout.write(new)
