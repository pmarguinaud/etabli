# Sourced at the end of every %post: manifest and definition history, then cleanup.

# The base image's user ubuntu (uid 1000): the runtime keeps its name for a host user with uid 1000, who would then be
# "ubuntu" in the container (id -un, $USER of some tools, ~ in prompts); removed from every revision
if getent passwd ubuntu > /dev/null
then
  userdel ubuntu
fi
if getent group ubuntu > /dev/null
then
  groupdel ubuntu
fi
rm -rf /home/ubuntu

mkdir -p /etabli/defs

# Package manifest: `etabli image upgrade` checks that every line of the current
# revision's manifest is still in the new one (packages may only be added)
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort > /etabli/packages.txt

cp /etabli/build/image.def /etabli/defs/r$REVISION.def
cp /etabli/build/params.sh /etabli/defs/r$REVISION.params.sh

rm -rf /etabli/build
