FROM python:3.12-slim

# 国内网络默认走镜像源；可通过 --build-arg 覆盖
ARG DEBIAN_MIRROR=mirrors.aliyun.com
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

RUN sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY voicedistinct ./voicedistinct
RUN pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" .

VOLUME /data
# 无参数时默认常驻；显式命令仍直接执行，例如 docker run <image> ffmpeg -version
ENTRYPOINT ["/bin/sh", "-c", "exec \"$@\"", "entrypoint"]
CMD ["sleep", "infinity"]