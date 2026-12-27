FROM python:3.12-alpine

WORKDIR /app
COPY recipe-hub.py /app/recipe-hub.py
COPY run.sh /app/run.sh
RUN chmod +x /app/recipe-hub.py /app/run.sh

CMD ["/app/run.sh"]
