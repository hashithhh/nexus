"""Loopback only. Run with benchmarks/load.sh."""

import os

from locust import HttpUser, between, task


class Reader(HttpUser):
    wait_time = between(3, 7)

    def on_start(self):
        self.client.headers.update({"Authorization": "Bearer " + os.environ["READER_TOKEN"]})

    @task(2)
    def sessions(self):
        self.client.get("/api/v1/sessions")

    @task
    def documents(self):
        self.client.get("/api/v1/documents")

    @task(2)
    def retrieve(self):
        with self.client.post(
            "/api/v1/documents/search",
            json={"query": "solar efficiency panel", "limit": 5},
            catch_response=True,
        ) as response:
            if response.status_code == 200 and len(response.json()["results"]) != 5:
                response.failure("Missing search results")
