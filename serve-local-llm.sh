#!/bin/sh
set -eu
umask 077
model_uid=$(id -u)
model_directory=${NCI_OLLAMA_MODELS:-/tmp/nci-repair-models-$model_uid}
case "$model_directory" in /tmp/*) ;; *) echo 'Model directory must be under /tmp' >&2; exit 1 ;; esac
if [ -L "$model_directory" ]; then
  echo 'Refusing a symlink as the model directory' >&2
  exit 1
fi
mkdir -p "$model_directory"
if [ ! -O "$model_directory" ]; then
  echo 'Model directory must be owned by the current user' >&2
  exit 1
fi
chmod 700 "$model_directory"
export OLLAMA_MODELS="$model_directory"
export OLLAMA_NO_CLOUD=1
export OLLAMA_HOST=127.0.0.1:11434
exec ollama serve
