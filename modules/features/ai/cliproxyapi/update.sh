#!/bin/sh

set -eu

account=${CPA_ACCOUNT:?}
releases=${CPA_RELEASES:?}
release=${CPA_RELEASE:?}
configure=${CPA_CONFIGURE:?}
settings=${CPA_SETTINGS:?}
models_cache=${CPA_MODELS_CACHE:?}
runtime_config=${CPA_RUNTIME_CONFIG:?}
secrets=${CPA_SECRETS:?}
port=${CPA_PORT:?}

runuser -u "${account}" -- "${release}" install --state "${releases}" --version latest
runtime_dir=$(dirname "${runtime_config}")
if [ -d "${runtime_dir}" ]; then
    runuser -u "${account}" -- "${configure}" --settings "${settings}" --models-cache "${models_cache}" --secrets "${secrets}" --out "${runtime_config}"
else
    runuser -u "${account}" -- "${configure}" --settings "${settings}" --models-cache "${models_cache}" --secrets "${secrets}"
fi
pid=$(systemctl show cliproxyapi.service --property MainPID --value)
if [ "${pid}" != 0 ]; then
    running=$(readlink "/proc/${pid}/exe" || true)
    selected=$(readlink -f "${releases}/current/cli-proxy-api")
    if [ "${running}" != "${selected}" ]; then
        # Clients may hold connections open indefinitely, so a busy port only
        # defers the restart for a day after the release was selected.
        connections=$(ss -Htn state established "( sport = :${port} )")
        selected_at=$(stat -c %Y "${releases}/current")
        now=$(date +%s)
        if [ -n "${connections}" ] && [ "$((now - selected_at))" -lt 86400 ]; then
            echo "cliproxyapi has established connections on port ${port}; deferring restart"
        else
            systemctl try-restart cliproxyapi.service
        fi
    fi
fi
