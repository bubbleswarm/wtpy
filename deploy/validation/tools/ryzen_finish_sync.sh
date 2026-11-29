#!/bin/sh
cd /home/ubuntu/wt-validation || exit 9
echo "b64=$(wc -c < fix.b64)"
base64 -d fix.b64 > fix.tgz && echo decode_ok
cd src-20261129t0621z || exit 9
tar -xzf ../fix.tgz && echo extract_ok
sha256sum -c deploy/validation/evidence/ryzen-copy-manifest.sha256 2>/dev/null | grep -c ": OK$"
sha256sum -c deploy/validation/evidence/ryzen-copy-manifest.sha256 2>&1 | grep "FAILED" | grep -v __pycache__ | head -5
echo "---"; ls -1 tests | head -20
echo "--- constraint files ---"; ls -l deploy/docker/constraints.txt; find tests -maxdepth 2 -name "*constraint*" 2>/dev/null | head -5
