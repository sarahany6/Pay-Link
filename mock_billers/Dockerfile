FROM python:3.12-slim
WORKDIR /srv
COPY mock_billers/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mock_billers/ .