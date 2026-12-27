# Test image: the same Python and the same package versions as the Windows .venv
# (requirements-test.txt is its `pip freeze --all`, without the editable plantmon line).
# Why a container: docs/deviations.md, 2026-12-27.
FROM python:3.15.0-slim
# git: some tests read the repository history.
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* && git config --system --add safe.directory /repo
COPY requirements-test.txt /tmp/requirements-test.txt
RUN pip install --no-cache-dir -r /tmp/requirements-test.txt
COPY forward.py /opt/forward.py
ENV PYTHONPATH=/repo/src PYTHONDONTWRITEBYTECODE=1
WORKDIR /repo
