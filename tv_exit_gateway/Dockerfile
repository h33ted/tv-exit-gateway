ARG BUILD_FROM
FROM ${BUILD_FROM}

ARG BUILD_ARCH
ARG TAILSCALE_VERSION=1.104.7

# iproute2 for netns/macvlan, iptables for NAT (tailscaled manages its own rules too),
# dnsmasq so LAN clients' DNS leaves through the exit node, curl for the egress probe.
RUN apk add --no-cache iproute2 iptables ip6tables curl dnsmasq ca-certificates \
    && case "${BUILD_ARCH}" in \
         amd64) TS_ARCH=amd64 ;; \
         aarch64) TS_ARCH=arm64 ;; \
         *) echo "unsupported arch ${BUILD_ARCH}" >&2; exit 1 ;; \
       esac \
    && curl -fsSL "https://pkgs.tailscale.com/stable/tailscale_${TAILSCALE_VERSION}_${TS_ARCH}.tgz" \
       | tar -xz -C /tmp \
    && install -m 0755 \
         "/tmp/tailscale_${TAILSCALE_VERSION}_${TS_ARCH}/tailscale" \
         "/tmp/tailscale_${TAILSCALE_VERSION}_${TS_ARCH}/tailscaled" \
         /usr/local/bin/ \
    && rm -rf /tmp/tailscale_*

COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY gatewayd /app/gatewayd

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1

ENTRYPOINT []
CMD ["python3", "-m", "gatewayd"]
