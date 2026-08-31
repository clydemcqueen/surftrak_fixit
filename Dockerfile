# Stage 1: build dependencies (gcc is needed on linux/arm/v7 to compile aiohttp)
FROM python:3.12-bookworm AS builder

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Stage 2: minimal runtime image
FROM python:3.12-slim-bookworm

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy the app after dependencies so code edits don't invalidate the pip layer
COPY app /app

# For web app:
EXPOSE 8080/tcp

LABEL version="v1.1.0-beta.1-dev"

# Reference:
# https://blueos.cloud/docs/blueos/1.2/development/extensions
# https://docs.docker.com/engine/api/v1.41/#tag/Container/operation/ContainerCreate
LABEL permissions='\
{\
  "ExposedPorts": {\
    "8080/tcp": {},\
  },\
  "HostConfig": {\
    "ExtraHosts": ["host.docker.internal:host-gateway"],\
    "PortBindings": {\
      "8080/tcp": [\
        {\
          "HostPort": ""\
        }\
      ]\
    }\
  },\
  "Env": [\
    "MAVLINK2REST_URL=http://host.docker.internal/mavlink2rest/v1",\
  ],\
}'
LABEL authors='[\
    {\
        "name": "Clyde McQueen",\
        "email": "clyde@mcqueen.net"\
    }\
]'
LABEL company='{\
        "about": "",\
        "name": "Discovery Bay",\
        "email": "clyde@mcqueen.net"\
    }'
LABEL type="tool"
LABEL tags='[\
    "surftrak",\
]'
LABEL readme='https://raw.githubusercontent.com/clydemcqueen/surftrak_fixit/{tag}/README.md'
LABEL links='{\
    "website": "https://github.com/clydemcqueen/surftrak_fixit",\
    "support": "https://github.com/clydemcqueen/surftrak_fixit/issues"\
}'
LABEL requirements="core >= 1.1"

ENTRYPOINT cd /app && python main.py --mavlink2rest_url $MAVLINK2REST_URL
