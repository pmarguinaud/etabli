# Sourced at the end of every %post: manifest and definition history, then cleanup.

mkdir -p /etabli/defs

# Package manifest: `etabli image upgrade` checks that every line of the current
# revision's manifest is still in the new one (packages may only be added)
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort > /etabli/packages.txt

cp /etabli/build/image.def /etabli/defs/r$REVISION.def
cp /etabli/build/params.sh /etabli/defs/r$REVISION.params.sh

rm -rf /etabli/build
