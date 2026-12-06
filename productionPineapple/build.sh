#!/bin/bash
# productionPineapple build (okamotodesigns). Adapted from Hak5's module template.
#
#   ./build.sh           build into dist/productionPineapple
#   ./build.sh package   ...and make productionPineapple-<version>.tar.gz
#   ./build.sh copy      ...and scp it onto the Pineapple (ssh host "pineapple")
#
# Needs Node + npm. Run "npm install --legacy-peer-deps" once first.

set -e
cd "$(dirname "$0")"
MODULENAME=productionPineapple
SRC=projects/$MODULENAME/src
OUT=dist/$MODULENAME

command -v npx >/dev/null || export PATH="/c/Program Files/nodejs:$PATH"   # Git Bash on Windows
command -v npx >/dev/null || { echo "[!] Node/npx not found"; exit 1; }
[ -d node_modules ] || { echo "[!] run: npm install --legacy-peer-deps"; exit 1; }

echo "[*] Building Angular panel"
NG_CLI_ANALYTICS=false NODE_OPTIONS=--openssl-legacy-provider npx ng build --prod > build.log 2>&1 \
    || { echo "[!] Angular build failed, see build.log"; exit 1; }

echo "[*] Assembling module"
rm -rf bundletmp
mv $OUT/bundles bundletmp
rm -rf $OUT
mkdir -p $OUT
cp bundletmp/$MODULENAME.umd.js $OUT/
rm -rf bundletmp
cp $SRC/module.json $SRC/module.svg $SRC/module.py $OUT/
cp -r $SRC/assets $OUT/
# the docs ride along and show up on the drop's library shelf
mkdir -p $OUT/assets/drop/docs
cp README.md TROUBLESHOOTING.md $OUT/assets/drop/docs/
# shell scripts must have unix line endings on the device
find $OUT -name '*.sh' -o -name '*.py' | xargs sed -i 's/\r$//'

VERS=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' $OUT/module.json)

if [[ $1 == "package" ]]; then
    echo "[*] Packaging $MODULENAME $VERS"
    (cd dist && tar -czf ../$MODULENAME-$VERS.tar.gz $MODULENAME)
elif [[ $1 == "copy" ]]; then
    echo "[*] Copying to the Pineapple"
    scp -r $OUT pineapple:/pineapple/modules/
fi

echo "[*] Done: $OUT ($VERS)"
