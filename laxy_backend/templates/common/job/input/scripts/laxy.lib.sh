#!/bin/bash

#
# laxy_backend/templates/common/job/input/scripts/laxy.lib.sh
#

function remove_secrets() {
    if [[ ${DEBUG} != "yes" ]]; then
      # Brief wait to let any outstanding requests finish
      sleep 10
      rm -f "${AUTH_HEADER_FILE}"
    fi
}

function get_input_data_urls() {
    # Output is one URL one per line
    local urls
    # urls=$(jq '.sample_cart.samples[].files[][]' <"${PIPELINE_CONFIG}" | sed s'/"//g')
    urls=$(jq '.params.fetch_files[]' <"${PIPELINE_CONFIG}" | sed s'/"//g')
    echo "${urls}"
}

function capture_environment_variables() {
    # We single quote values so that `source job_env.out` should work
    (
        set +o xtrace
        env | sed 's/^\(.*\)=\(.*\)$/\1='\''\2'\''/' >"${JOB_PATH}/output/job_env.out"
    )
}

function update_permissions() {
    send_event "JOB_INFO" "Updating Unix file permissions for job outputs on compute node."

    # This can be used to update the permission on files after job completion
    # (eg if you want to automatically share files locally with a group of users on a compute resource).
    chmod "${JOB_DIR_PERMS}" "${JOB_PATH}"
    find "${JOB_PATH}" -type d -exec chmod "${JOB_DIR_PERMS}" {} \;
    find "${JOB_PATH}" -type f -exec chmod "${JOB_FILE_PERMS}" {} \;
}

function send_event() {
    local event=${1:-"HEARTBEAT"}
    local message=${2:-""}
    local extra=${3:-"{}"}
    # escape double quotes since this is JSON nested inside JSON ?
    # extra=$(sed 's/"/\\"/g' <<< "${extra}")

    # || true so we don't stop on errors irrespective of set -o errexit state,
    # so if a curl call fails we don't bring down the whole script
    # NOTE: curl v7.55+ is required to use -H @filename

    VERBOSITY="--silent"
    if [[ "${DEBUG}" == "yes" ]]; then
        # NOTE: verbose mode should NOT be used in production since it prints
        # full headers to stdout/stderr, including Authorization tokens.
        # Use -v only: -vv/-vvv on modern curl floods logs with per-byte [WRITE] trace lines.
        VERBOSITY="-v"
    fi

    curl -X POST \
         ${CURL_INSECURE} \
         -H "Content-Type: application/json" \
         -H @"${AUTH_HEADER_FILE}" \
         -o /dev/null \
         -w "%{http_code}" \
         --connect-timeout 10 \
         --max-time 10 \
         --retry 8 \
         --retry-max-time 600 \
         -d '{"event":"'"${event}"'","message":"'"${message}"'","extra":'"${extra}"'}' \
         ${VERBOSITY} \
         "${JOB_EVENT_URL}" || true
}

function send_job_finished() {
    local _exit_code=$1
    curl -X PATCH \
         ${CURL_INSECURE} \
         -H "Content-Type: application/json" \
         -H @"${AUTH_HEADER_FILE}" \
         --silent \
         -o /dev/null \
         -w "%{http_code}" \
         --connect-timeout 10 \
         --max-time 10 \
         --retry 8 \
         --retry-max-time 600 \
         -d '{"exit_code":'"${_exit_code}"'}' \
         "${JOB_COMPLETE_CALLBACK_URL}"
}

function send_error() {
    local _step="$1"
    local _reason="$2"
    local _exit_code=${3:-$?}
    send_event "JOB_ERROR" \
               "Error - ${_reason} (${_step})" \
               '{"exit_code":'"${_exit_code}"',"step":"'"${_step}"'","reason":"'"${_reason}"'"}'
}

function fail_job() {
    local _step="$1"
    local _reason="$2"
    local _exit_code=${3:-$?}
    send_error "${_step}" "${_reason}" "${_exit_code}"
    send_job_finished "${_exit_code}"
    update_permissions || true
    remove_secrets
    exit ${_exit_code}
}

function finalize_job() {
    local _exit_code=${1:-$?}
    
    if [[ ${_exit_code} -ne 0 ]]; then
      send_event "JOB_PIPELINE_FAILED" "Pipeline failed." '{"exit_code":'"${_exit_code}"'}'
    else
      send_event "JOB_PIPELINE_COMPLETED" "Pipeline completed." '{"exit_code":'"${_exit_code}"'}'
    fi

    send_job_finished "${_exit_code}"
    update_permissions || true
    remove_secrets
    exit ${_exit_code}
}

function send_job_metadata() {
    local metadata="$1"
    curl -X PATCH \
         ${CURL_INSECURE} \
         -H "Content-Type: application/merge-patch+json" \
         -H @"${AUTH_HEADER_FILE}" \
         --silent \
         -o /dev/null \
         -w "%{http_code}" \
         --connect-timeout 10 \
         --max-time 10 \
         --retry 8 \
         --retry-max-time 600 \
         -d "${metadata}" \
         "${JOB_COMPLETE_CALLBACK_URL}"
}

function download_somehow() {
    # A very determined download function
    # Finds something, _ANYTHING_ that might help us download a file over HTTPS
    # This is primarily used to bootstrap a conda installation - after
    # that we can use the curl installed by conda.
    #
    # (We don't include the most bare-bones solution that only uses 
    #  /dev/tcp/$host/$port since we need HTTPS, not just HTTP)

    local url=$1
    local filename=$2
    if which wget; then
        wget --directory-prefix "${TMP}" -c "${url}"
    elif which curl; then
        curl "${url}" >"${TMP}/${filename}"
    elif which python && [[ "$(python --version | cut -d '.' -f 1)" == "Python 3" ]]; then
        python3 -c "from urllib.request import urlretrieve; urlretrieve('${url}', '${filename}')"
    elif which python && [[ "$(python --version | cut -d '.' -f 1)" == "Python 2" ]]; then
        python -c "from urllib import urlretrieve; urlretrieve('${url}', '${filename}')"
    elif which GET; then
        GET "${url}" >"${filename}"
    elif perl -MLWP::Simple=getstore -e"exit 0;"; then
        perl -MLWP::Simple=getstore -e"getstore('${url}', '${filename}');" 
    elif which openssl; then
        read proto server path <<<$(echo ${url//// })
        local scheme=${proto//:*}
        local url_path=/${path// //}
        local host=${server//:*}
        local port=${server//*:}
        if [[ "${host}" == "${port}" ]]; then
            [[ "${scheme}" == 'http' ]] && port=80;
            [[ "${scheme}" == 'https' ]] && port=443;
        fi

        echo -e"GET ${url_path} HTTP/1.0\nHost: ${host}\n\n" | openssl s_client -quiet -connect "${host}:${port}" >"${filename}"
    else
        return 1
    fi
}

# Apptainer forwards SSL_CERT_FILE / REQUESTS_CA_BUNDLE / CURL_CA_BUNDLE.
# _use_system_ca_bundle sets those to the compute node's trust store (on RHEL,
# /etc/pki/tls/certs/ca-bundle.crt). That path is not in the Debian downloader
# image, and requests aborts before downloading. Copy the bundle onto JOB_PATH,
# which is already bind-mounted at the same path, and point the vars at the copy
# for this process only. Host curl/conda keep the original paths.
function _laxydl_exec() {
    if [[ -z "${LAXYDL_APPTAINER_PREFIX:-}" ]]; then
        command "$@"
        return $?
    fi

    local host_ca=""
    host_ca="$(_system_ca_bundle)" || true
    if [[ -n "${host_ca}" && -n "${JOB_PATH:-}" ]]; then
        local container_ca="${JOB_PATH}/.host-ca-bundle.crt"
        if cp -f "${host_ca}" "${container_ca}"; then
            env \
                "SSL_CERT_FILE=${container_ca}" \
                "REQUESTS_CA_BUNDLE=${container_ca}" \
                "CURL_CA_BUNDLE=${container_ca}" \
                ${LAXYDL_APPTAINER_PREFIX} "$@"
            return $?
        fi
    fi

    env -u SSL_CERT_FILE -u REQUESTS_CA_BUNDLE -u CURL_CA_BUNDLE \
        ${LAXYDL_APPTAINER_PREFIX} "$@"
}

function download_input_data() {
    if [[ "${JOB_INPUT_STAGED}" == "no" ]]; then
        local DESTINATION_PATH="$1"
        local TAG="$2"

        local TYPE_TAGS_ARG=""
        if [[ ! -z "${TAG}" ]]; then
            TYPE_TAGS_ARG="--type-tags ${TAG}"
        fi

        LAXYDL_APPTAINER_PREFIX="${LAXYDL_APPTAINER_PREFIX:-}"

        mkdir -p "${DOWNLOAD_CACHE_PATH}"

        LAXYDL_EXTRA_ARGS=""
        if [[ "${LAXYDL_USE_ARIA2C}" != "yes" ]]; then
            LAXYDL_EXTRA_ARGS=" ${LAXYDL_EXTRA_ARGS} --no-aria2c "
        fi

        _laxydl_exec laxydl download \
            ${LAXYDL_INSECURE} \
            -vvv \
            ${LAXYDL_EXTRA_ARGS} \
            --cache-path "${DOWNLOAD_CACHE_PATH}" \
            --no-progress \
            --unpack \
            --parallel-downloads "${LAXYDL_PARALLEL_DOWNLOADS}" \
            --event-notification-url "${JOB_EVENT_URL}" \
            --event-notification-auth-file "${AUTH_HEADER_FILE}" \
            --pipeline-config "${PIPELINE_CONFIG}" \
            ${TYPE_TAGS_ARG} \
            --create-missing-directories \
            --skip-existing \
            --destination-path "${DESTINATION_PATH}"

        DL_EXIT_CODE=$?
        # (Commented, since we should catch the error code outside this function
        #  and decide to fail or something else)
        # if [[ $DL_EXIT_CODE != 0 ]]; then
        #     send_job_finished $DL_EXIT_CODE
        # fi
        return ${DL_EXIT_CODE}
    fi
}

# True when $1 is a lower version than $2 (GNU sort -V).
_ver_lt() {
    local left="${1:-0}"
    local right="${2:-0}"
    [[ "${left}" != "${right}" && "$(printf '%s\n%s\n' "${left}" "${right}" | sort -V | head -n1)" == "${left}" ]]
}

# First readable OS CA bundle. Empty when this host has none of the usual paths.
function _system_ca_bundle() {
    local candidate
    for candidate in \
        /etc/ssl/certs/ca-certificates.crt \
        /etc/pki/tls/certs/ca-bundle.crt \
        /etc/ssl/ca-bundle.pem \
        /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem
    do
        if [[ -s "${candidate}" ]]; then
            echo "${candidate}"
            return 0
        fi
    done
    return 1
}

# conda, pip and certifi each ship a CA bundle. An old conda (the base env on
# existing compute hosts is often 22.x) vendors its own copy and will not see
# an updated OS trust store. Upgrading the conda package itself is a solve of
# Python plus conda and blocks every job. Point conda at the OS bundle instead.
# Returns 1 when no OS bundle was found.
function _use_system_ca_bundle() {
    local ca_bundle conda_bin
    ca_bundle="$(_system_ca_bundle)" || return 1
    export CONDA_SSL_VERIFY="${ca_bundle}"
    export SSL_CERT_FILE="${ca_bundle}"
    export REQUESTS_CA_BUNDLE="${ca_bundle}"
    export CURL_CA_BUNDLE="${ca_bundle}"

    conda_bin="${CONDA_BASE}/bin/conda"
    [[ -x "${conda_bin}" ]] || return 0
    "${conda_bin}" config --system --set ssl_verify "${ca_bundle}" \
        || "${conda_bin}" config --file "${CONDA_BASE}/.condarc" --set ssl_verify "${ca_bundle}" \
        || true
    return 0
}

function ensure_conda_trust_store() {
    local py="${CONDA_BASE}/bin/python"
    [[ -x "${CONDA_BASE}/bin/conda" && -x "${py}" ]] || return 0

    if _use_system_ca_bundle; then
        # Base pip/certifi are only used before the pipeline env is activated.
        # pip 26 needs Python >= 3.9; older base installs keep using the OS bundle.
        local py_ver
        py_ver="$("${py}" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo 0)"
        if ! _ver_lt "${py_ver}" "3.9"; then
            ensure_pip_trust_store "${py}" || true
        fi
        return 0
    fi

    # No OS bundle on this host. Fall back to replacing the bundles conda ships.
    local conda_bin="${CONDA_BASE}/bin/conda"
    local conda_ver certifi_ver pip_ver
    conda_ver="$("${conda_bin}" --version 2>/dev/null | awk '{print $NF}')"
    certifi_ver="$("${py}" -c 'import certifi; print(certifi.__version__)' 2>/dev/null || echo 0)"
    pip_ver="$("${py}" -c 'import pip; print(pip.__version__)' 2>/dev/null || echo 0)"

    if _ver_lt "${conda_ver}" "26.9.4" || _ver_lt "${certifi_ver}" "2026.10.19" || _ver_lt "${pip_ver}" "26.2.2"; then
        send_event "JOB_INFO" "Updating conda environment."
        "${conda_bin}" install --yes -n base "conda>=26.9.4" "certifi>=2026.10.19" "pip>=26.2.2" ca-certificates || return 1
    fi
}

function ensure_pip_trust_store() {
    local py="$1"
    [[ -x "${py}" ]] || return 0

    local pip_ver certifi_ver
    pip_ver="$("${py}" -c 'import pip; print(pip.__version__)' 2>/dev/null || true)"
    if [[ -n "${pip_ver}" ]] && _ver_lt "${pip_ver}" "26.2.2"; then
        "${py}" -m pip install --disable-pip-version-check -U "pip>=26.2.2" || return 1
    fi
    certifi_ver="$("${py}" -c 'import certifi; print(certifi.__version__)' 2>/dev/null || true)"
    if [[ -n "${certifi_ver}" ]] && _ver_lt "${certifi_ver}" "2026.10.19"; then
        "${py}" -m pip install --disable-pip-version-check -U "certifi>=2026.10.19" || return 1
    fi
}

function install_miniconda() {
    send_event "JOB_INFO" "Installing/detecting local conda installation."

    if [[ ! -d "${CONDA_BASE}" ]]; then
        # TODO: On some older systems (eg Centos 7.7, gcc 8.1.0) the latest Miniconda installer seems to segfault
        #       Miniconda3-4.4.10-Linux-x86_64.sh appears to work, but still segfaults when attempting
        #       conda update. Maybe a running inside a pre-baked Singularity image is the solution here ?
        local url="https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh"
        local filename="Miniconda3-latest-Linux-x86_64.sh"
        download_somehow "${url}" "${TMP}/${filename}" || return 1

        chmod +x "${TMP}/${filename}"
        "${TMP}/${filename}" -b -p "${CONDA_BASE}"
    fi
}

function install_miniforge() {
    send_event "JOB_INFO" "Installing/detecting local conda installation (Miniforge)."

    if [[ ! -d "${CONDA_BASE}" ]]; then
        local filename="Miniforge3-$(uname)-$(uname -m).sh"
        local url="https://github.com/conda-forge/miniforge/releases/latest/download/${filename}"

        download_somehow "${url}" "${TMP}/${filename}" || return 1

        chmod +x "${TMP}/${filename}"
        "${TMP}/${filename}" -b -p "${CONDA_BASE}"
    fi
}

function init_conda_env() {

    CONDA_INSTALL_BINARY=mamba
    #CONDA_INSTALL_BINARY=conda

    # By convention, we name our Conda environments after {pipeline}-{version}
    # Each new pipeline version has it's own Conda env
    local env_name="${1}-${2}"
    local pip="${CONDA_BASE}/envs/${env_name}/bin/pip"

    # Conda activate misbehaves if nounset and errexit are set
    # https://github.com/conda/conda/issues/3200
    set +o nounset

    # miniconda3's bin/activate script activates "$@" when sourced, and a
    # sourced script inherits the calling function's positional params -
    # without this, it picks up this function's own "${1}" "${2}" (eg
    # "nf-core-rnaseq" "default") and fails with
    # "ArgumentError: activate does not accept more than one argument".
    set --
    source "${CONDA_BASE}/bin/activate"

    ensure_conda_trust_store || return 1

    # A directory existing isn't enough to know the env is usable - env creation can fail
    # partway through (eg the pip step), leaving a broken directory behind that would
    # otherwise be silently reused forever. We key the completion marker on a hash of the
    # environment spec file, so editing conda_environment(_explicit).yml/txt also triggers
    # a rebuild rather than silently reusing a now-stale environment.
    local _env_spec_file="${INPUT_CONFIG_PATH}/conda_environment.yml"
    [[ -f "${INPUT_CONFIG_PATH}/conda_environment_explicit.txt" ]] && _env_spec_file="${INPUT_CONFIG_PATH}/conda_environment_explicit.txt"
    local _env_spec_hash
    _env_spec_hash=$(md5sum "${_env_spec_file}" | cut -d' ' -f1)
    local _env_ready_marker="${CONDA_BASE}/envs/${env_name}/.laxy_env_ready-${_env_spec_hash}"
    if [[ -d "${CONDA_BASE}/envs/${env_name}" ]] && [[ ! -f "${_env_ready_marker}" ]]; then
        send_event "JOB_INFO" "Removing incomplete or outdated conda environment ${env_name} from a previous install"
        rm -rf "${CONDA_BASE}/envs/${env_name}"
    fi

    if [[ ! -f "${_env_ready_marker}" ]]; then
        send_event "JOB_INFO" "Installing dependencies (conda environment ${env_name})"

        # Accept the terms of service for the conda channels. CONDA_PLUGINS_AUTO_ACCEPT_TOS
        # covers conda versions/plugins that enforce channel ToS without needing the `conda tos`
        # subcommand at all: https://www.anaconda.com/docs/getting-started/tos-plugin#ci%2Fcd-environments
        # The explicit `conda tos accept` calls are best-effort on top of that, since older conda
        # installs (lacking the tos plugin) don't have this subcommand at all.
        export CONDA_PLUGINS_AUTO_ACCEPT_TOS=true
        conda tos accept --override-channels --channel https://repo.anaconda.com/pkgs/main || true
        conda tos accept --override-channels --channel https://repo.anaconda.com/pkgs/r || true

        # First we update conda itself
        ${CONDA_BASE}/bin/conda update --yes -n base conda || return 1

        # Install mamba, for faster environment installs
        if [[ "${CONDA_INSTALL_BINARY}" == "mamba" ]]; then
            CONDA_INSTALL_BINARY=${CONDA_BASE}/bin/mamba
            ${CONDA_BASE}/bin/conda install --yes -n base -c conda-forge mamba || CONDA_INSTALL_BINARY="conda"
            ${CONDA_BASE}/bin/conda update --yes -n base -c conda-forge mamba || CONDA_INSTALL_BINARY="conda"
        fi

        # Put git, curl and jq in the base env, since we generally need them
        # We need gcc to compile some pip dependencies for laxydl, so grab that too :/
        ${CONDA_INSTALL_BINARY} install --yes -n base -c conda-forge curl git jq gcc_linux-64 || return 1

        # Create an empty environment
        # conda create --yes -m -n "${env_name}" || return 1

##       TODO: Also consider `conda-pack` support to find and use pre-packaged environment tarballs
##       https://conda.github.io/conda-pack/ - less likely to break than an enviroment.yml (on a single arch)
#        CONDA_PACK_PATH="${JOB_PATH}/../conda-pack"
#        if [[ -f "${CONDA_PACK_PATH}/${env_name}.tar.gz" ]]; then
#          mkdir -p "${CONDA_BASE}/envs/${env_name}"
#          tar -xzf  "${CONDA_PACK_PATH}/${env_name}.tar.gz" -C "${CONDA_BASE}/envs/${env_name}"
#          conda activate "${CONDA_BASE}/envs/${env_name}" || return 1
#          conda-unpack || return 1
#        fi

        if [[ -f "${INPUT_CONFIG_PATH}/conda_environment_explicit.txt" ]]; then
            # Create environment with explicit dependencies
            ${CONDA_INSTALL_BINARY} create --name "${env_name}" --file "${INPUT_CONFIG_PATH}/conda_environment_explicit.txt" || return 1
        else
            # Create from an environment (yml) file
            ${CONDA_INSTALL_BINARY} env create --name "${env_name}" --file "${INPUT_CONFIG_PATH}/conda_environment.yml" || return 1
        fi

        touch "${_env_ready_marker}"
    fi

    # We shouldn't need to do this .. but it seems required for _some_ environments (ie M3)
    export JAVA_HOME="${CONDA_BASE}/envs/${env_name}/jre"

    # shellcheck disable=SC1090
    # source "${CONDA_BASE}/bin/activate" "${CONDA_BASE}/envs/${env_name}"
    conda activate "${CONDA_BASE}/envs/${env_name}" || return 1
    # Activation points SSL_CERT_FILE at this env's own ca-certificates file,
    # which is not updated when base changes. Put the OS bundle back.
    _use_system_ca_bundle || true
    ensure_pip_trust_store "${CONDA_PREFIX}/bin/python" || return 1

    # Capture conda environment files
    conda env export >"${INPUT_CONFIG_PATH}/conda_environment.snapshot.yml" || true
    conda list --explicit >"${INPUT_CONFIG_PATH}/conda_environment_explicit.snapshot.txt" || true

    # We can't use send_event BEFORE the env is activated since we rely on a recent
    # version of curl (>7.55)
    send_event "JOB_INFO" "Successfully activated conda environment (${env_name})."

    set -o nounset
}

function update_laxydl() {
     # Requires conda environment to be activated first
     # local pip="${CONDA_BASE}/bin/pip"
     # CONDA_PREFIX is set when the conda environment is activated
     local pip="${CONDA_PREFIX}/bin/pip"
     # "${pip}" install -U --process-dependency-links "git+https://github.com/MonashBioinformaticsPlatform/laxy#egg=laxy_downloader&subdirectory=laxy_downloader"
     # local LAXYDL_BRANCH=develop
     ${pip} install --upgrade --ignore-installed --force-reinstall \
            "laxy_downloader @ git+https://github.com/MonashBioinformaticsPlatform/laxy@${LAXYDL_BRANCH}#egg=laxy_downloader&subdirectory=laxy_downloader"
}

function add_to_manifest() {
    # Call like:
    # add_to_manifest "*.bam" "bam,alignment" '{"some":"extradata"}'

    # Writes manifest.csv with lines like:
    # checksum,filepath,type_tags,metadata
    # "md5:c0a248f159f700a340361e07421e3e62","output/sikRun/bamFiles/SRR5963435_ss_sorted_mdups.bam","bam,alignment",{"metadata":"datadata"}
    #" md5:eb8c7a1382f1ef0cf984749a42e136bc","output/sikRun/bamFiles/SRR5963441_ss_sorted_mdups.bam","bam,alignment",{"metadata":"datadata"}

    local manifest_path="${JOB_PATH}/manifest.csv"
    # env rather than a prefix assignment, since some run_job.sh scripts make this readonly (and unexported)
    env DOWNLOAD_CACHE_PATH="${DOWNLOAD_CACHE_PATH:-}" \
        python3 "${INPUT_SCRIPTS_PATH}/add_to_manifest.py" "${manifest_path}" "$1" "$2" "${3:-}"
}