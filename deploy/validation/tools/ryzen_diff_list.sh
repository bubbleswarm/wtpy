#!/bin/sh
cd /home/ubuntu/wt-validation/src-20261129t0621z || exit 9
sha256sum -c deploy/validation/evidence/ryzen-copy-manifest.sha256 2>&1 | grep FAILED | sed "s/: FAILED.*//" | grep -v __pycache__ > /tmp/failed.txt
echo "failed_count=$(wc -l < /tmp/failed.txt)"
echo "== by dir =="; cut -d/ -f1-4 /tmp/failed.txt | sort | uniq -c | sort -rn | head -10
echo "== sample =="; head -8 /tmp/failed.txt
echo "== missing vs differing =="
miss=0; diff=0
while read -r f; do if [ -e "$f" ]; then diff=$((diff+1)); else miss=$((miss+1)); fi; done < /tmp/failed.txt
echo "missing=$miss differing=$diff"
total=0
while read -r f; do s=$(stat -c %s "$f" 2>/dev/null || echo 0); total=$((total+s)); done < /tmp/failed.txt
echo "failed_bytes=$total"
