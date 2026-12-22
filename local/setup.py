"""Makes the same resources the platform's Terraform would, in the fake AWS. Safe to run again."""

import json

import boto3

NAME = "pixel-wall-dev"

sqs = boto3.client("sqs", region_name="eu-west-2")
dead = sqs.create_queue(QueueName=f"{NAME}-dlq")["QueueUrl"]
dead_arn = sqs.get_queue_attributes(QueueUrl=dead, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
sqs.create_queue(
    QueueName=NAME,
    Attributes={"RedrivePolicy": json.dumps({"deadLetterTargetArn": dead_arn, "maxReceiveCount": 5})},
)

account = boto3.client("sts", region_name="eu-west-2").get_caller_identity()["Account"]
s3 = boto3.client("s3", region_name="eu-west-2")
try:
    s3.create_bucket(
        Bucket=f"linkly-{NAME}-{account}",
        CreateBucketConfiguration={"LocationConstraint": "eu-west-2"},
    )
except s3.exceptions.BucketAlreadyOwnedByYou:
    pass

secrets = boto3.client("secretsmanager", region_name="eu-west-2")
login = json.dumps({"username": "app_admin", "password": "local-only"})
try:
    secrets.create_secret(Name="pixel-wall-local-db", SecretString=login)
except secrets.exceptions.ResourceExistsException:
    secrets.put_secret_value(SecretId="pixel-wall-local-db", SecretString=login)

print("Local queue, dead letter queue, bucket and secret are ready")
