# AutoCAN in a container, for a small computer that stays on. Reading your car needs the adapter inside the container.
#
#   docker build -f deploy/Dockerfile -t autocan .
#   docker run -d --name autocan --network host -v autocan:/data --restart unless-stopped autocan          wifi or network adapter
#   docker run ... --device /dev/ttyUSB0 --group-add "$(stat -c %g /dev/ttyUSB0)" autocan                  USB adapter
#   docker logs autocan 2>&1 | grep koppelcode | tail -1                                                  the code for your phone
#
# --network host: then AutoCAN shows the right address and finds cars and adapters on your network. With -p 8742:8742 it works too, but
# nothing on your network can be found. Every device pairs with the code first, also the computer the container runs on. Bluetooth needs
# the D-Bus of the host (-v /run/dbus:/run/dbus:ro); that was not tried. Other options go at the end: autocan --connect last --opname
FROM docker.io/library/rust:1.99-slim AS native
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/mat && /opt/mat/bin/pip install --no-cache-dir "maturin>=1.7,<2"
WORKDIR /src
COPY native/ native/
RUN cd native && /opt/mat/bin/maturin build --release --out /wheels

FROM docker.io/library/python:3.13-slim
WORKDIR /src
COPY --from=native /wheels/ /wheels/
COPY pyproject.toml constraints.txt README.md LICENSE THIRD_PARTY.md ./
COPY autocan/ autocan/
RUN pip install --no-cache-dir /wheels/*.whl && pip install --no-cache-dir -c constraints.txt . && rm -rf /src/* /wheels \
 && useradd --uid 10001 --home-dir /data --no-create-home --groups dialout autocan && install -d -o autocan -g autocan -m 0750 /data
WORKDIR /data
ENV AUTOCAN_HOME=/data PYTHONUNBUFFERED=1 LANGUAGE=nl
USER autocan
VOLUME /data
EXPOSE 8742
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8742/api/state', timeout=4)"]
ENTRYPOINT ["autocan", "--lan", "--no-browser"]
