# The VM side of vm-hands as a container: a virtual screen (Xvfb), a window manager,
# Firefox, xdotool, ImageMagick (screen capture) and python3 for the agent.
#   docker build -t vm-hands-vm .
#   docker run -d --name vm-hands-vm --shm-size=1g vm-hands-vm
# then set VM_HANDS_TRANSPORT=docker VM_HANDS_TARGET=vm-hands-vm VM_HANDS_USER=agent VM_HANDS_WM=openbox
FROM debian:bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      xvfb openbox xdotool imagemagick firefox-esr python3 bash ca-certificates fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --shell /bin/bash agent

ENV VM_HANDS_FIREFOX=firefox-esr
USER agent
WORKDIR /home/agent
CMD ["sleep", "infinity"]
