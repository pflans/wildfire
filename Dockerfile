FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN playwright install --with-deps chromium

COPY . .

ARG GIT_SHA=unknown
ARG DEPLOY_TIME=unknown
ENV GIT_SHA=${GIT_SHA}
ENV DEPLOY_TIME=${DEPLOY_TIME}

EXPOSE 5050

CMD ["flask", "run", "--host=0.0.0.0", "--port=5050"]
