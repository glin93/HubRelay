#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec ./hubrelay ui --open
