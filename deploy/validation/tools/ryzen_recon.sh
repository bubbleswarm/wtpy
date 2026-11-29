#!/bin/sh
echo "== identity =="
hostname; id -un; id -nG; date -u
echo "== docker =="
timeout 20 docker ps 2>&1 | head -2
echo "== wt-validation =="
ls -1 "$HOME/wt-validation" 2>/dev/null
echo "== existing src dirs =="
ls -d "$HOME"/wt-validation/src-* 2>/dev/null || echo "no src-<run> yet"
echo "== py314 =="
"$HOME"/wt-validation/py314/bin/python3.14 -VV 2>&1 | head -1
echo "== compilers in prefix =="
ls "$HOME"/wt-validation/py314/bin/ 2>/dev/null | grep -E "^(g\+\+|gcc|x86_64-conda-linux-gnu-(g\+\+|gcc))$" || echo "no compiler in prefix"
echo "== resource =="
df -hP "$HOME" | tail -1
nproc
echo "== ports =="
ss -ltnH 2>/dev/null | awk "{print \$4}" | grep -E ":(18099|8099)\$" || echo "none of 18099/8099 listening"
