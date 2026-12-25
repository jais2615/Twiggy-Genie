FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY data data
COPY planner.py main.py index.html run ./
RUN mkdir /store && chown nobody /store
ENV DB=/store/twiggy.db
USER nobody
EXPOSE 8000
CMD ["sh","run"]
