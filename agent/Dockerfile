# Lab image for the reference mesh agent (Linux). Not for production devices.
FROM alpine:3.20
RUN apk add --no-cache python3 wireguard-tools iproute2 iputils
COPY netloom_mesh_agent.py /usr/local/bin/netloom-mesh-agent
ENTRYPOINT ["python3", "/usr/local/bin/netloom-mesh-agent"]
