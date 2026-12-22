"""The queue, the bucket and the database secret. On the platform, Pod Identity supplies the credentials."""

import json
import re
import threading

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

LONG_POLL_SECONDS = 10


def describe(error):
    """One line for the status panel. The page is public, so the AWS account ID is hidden."""
    text = " ".join(str(error).split()) or type(error).__name__
    return re.sub(r"(?<!\d)\d{12}(?!\d)", "<account>", text)[:400]


class Aws:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.Lock()
        self.clients = {}
        self.names = {}

    def client(self, service):
        with self.lock:
            if service not in self.clients:
                options = {}
                if self.settings.endpoint_url:
                    options["s3"] = {"addressing_style": "path"}
                self.clients[service] = boto3.client(
                    service,
                    region_name=self.settings.region,
                    endpoint_url=self.settings.endpoint_url,
                    config=Config(
                        connect_timeout=3,
                        read_timeout=LONG_POLL_SECONDS + 5,
                        retries={"mode": "standard", "total_max_attempts": 2},
                        **options,
                    ),
                )
            return self.clients[service]

    # Queue

    def queue_url(self):
        if self.settings.queue_url:
            return self.settings.queue_url
        if "queue" not in self.names:
            answer = self.client("sqs").get_queue_url(QueueName=self.settings.queue_name)
            self.names["queue"] = answer["QueueUrl"]
        return self.names["queue"]

    def send(self, body):
        self.client("sqs").send_message(QueueUrl=self.queue_url(), MessageBody=body)

    def receive(self):
        answer = self.client("sqs").receive_message(
            QueueUrl=self.queue_url(),
            MaxNumberOfMessages=10,
            WaitTimeSeconds=LONG_POLL_SECONDS,
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        return answer.get("Messages", [])

    def delete(self, message):
        self.client("sqs").delete_message(
            QueueUrl=self.queue_url(), ReceiptHandle=message["ReceiptHandle"]
        )

    def retry_in(self, message, seconds):
        self.client("sqs").change_message_visibility(
            QueueUrl=self.queue_url(),
            ReceiptHandle=message["ReceiptHandle"],
            VisibilityTimeout=seconds,
        )

    def queue_facts(self):
        """The app cannot look inside the dead letter queue, but its own queue says which one it uses."""
        attributes = self.client("sqs").get_queue_attributes(
            QueueUrl=self.queue_url(),
            AttributeNames=["ApproximateNumberOfMessages", "RedrivePolicy"],
        )["Attributes"]
        redrive = json.loads(attributes.get("RedrivePolicy") or "{}")
        return {
            "waiting": int(attributes["ApproximateNumberOfMessages"]),
            "max_tries": int(redrive["maxReceiveCount"]) if redrive else None,
            "dead_letter_queue": redrive["deadLetterTargetArn"].rsplit(":", 1)[-1] if redrive else None,
        }

    # Bucket

    def bucket(self):
        if self.settings.bucket_name:
            return self.settings.bucket_name
        if "bucket" not in self.names:
            account = self.client("sts").get_caller_identity()["Account"]
            self.names["bucket"] = f"{self.settings.bucket_prefix}-{account}"
        return self.names["bucket"]

    def put(self, key, body, content_type):
        self.client("s3").put_object(Bucket=self.bucket(), Key=key, Body=body, ContentType=content_type)

    def get(self, key):
        """Returns None if the file does not exist."""
        try:
            return self.client("s3").get_object(Bucket=self.bucket(), Key=key)["Body"].read()
        except ClientError as error:
            if error.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise

    def keys(self, prefix):
        pages = self.client("s3").get_paginator("list_objects_v2").paginate(Bucket=self.bucket(), Prefix=prefix)
        return [item["Key"] for page in pages for item in page.get("Contents", [])]

    def remove(self, key):
        self.client("s3").delete_object(Bucket=self.bucket(), Key=key)

    # Secret

    def database_login(self):
        answer = self.client("secretsmanager").get_secret_value(SecretId=self.settings.db_secret_arn)
        secret = json.loads(answer["SecretString"])
        return secret["username"], secret["password"]
