# The VPS-like ssh host of the local staging stack (A0, service `host` of deploy/staging/compose.staging.yaml). It runs the REAL
# deploy/prod/host/setup-host.sh (mounted read-only at /opt/deploy/prod, never copied or changed) on its first start, so the accounts,
# the sshd drop-in, the key files and the gate are exactly those of the VPS. entrypoint.sh is the only staging-specific code.
#
# Base image pinned by digest (debian:trixie-slim, the same family as the VPS). To move: docker pull debian:trixie-slim, read
#   docker inspect --format '{{index .RepoDigests 0}}' debian:trixie-slim
# and replace the digest here and in tests/staging/test_staging_host.py (BASE_IMAGE).
FROM debian:trixie-slim@sha256:a72b4433de1cf7d6bae0c4cee74d0547f58601a643b3375f070c51600d63b6b2

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      openssh-server openssh-client python3 findutils procps socat \
 && rm -rf /var/lib/apt/lists/* \
 # the package generates host keys at build time; they would be baked into the image. entrypoint.sh installs the persisted ones.
 && rm -f /etc/ssh/ssh_host_*

COPY entrypoint.sh /usr/local/sbin/staging-host-entrypoint
RUN chmod 0755 /usr/local/sbin/staging-host-entrypoint

EXPOSE 22
ENTRYPOINT ["/usr/local/sbin/staging-host-entrypoint"]
