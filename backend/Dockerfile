# API 與 worker 共用的映像（build context 是專案根目錄，才能把 frontend/ 一起放進來）
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY backend/requirements.txt .
RUN pip install -r requirements.txt

COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/tests ./tests
COPY frontend /frontend
ENV FRONTEND_DIR=/frontend

RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8009
# 閒置連線保留 75 秒：要比前面的負載平衡器長（例如 AWS ALB 預設 60 秒），否則連線剛好被關掉時會出現偶發的 502
# 收到 SIGTERM 後最多等進行中的請求 40 秒（送出回答要等語音轉文字和追問判斷）；SSE 這類長連線到時間就切斷，前端會自己重連。
# 要比 k3s 的 terminationGracePeriodSeconds 扣掉 preStop 短（api.yaml：60 − 5）
# --no-server-header：回應不帶 Server: uvicorn，不對外透露後端用什麼框架
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8009", "--proxy-headers", "--no-server-header", "--timeout-keep-alive", "75", \
     "--timeout-graceful-shutdown", "40"]
