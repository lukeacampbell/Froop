"""JDM-T12 additive discovery keys; shared adoption tracked in JDM-Q07."""
SOURCE_ID = "jobicy.engineering"


def discovery_checkpoint():
    return {"PK": f"SOURCE#{SOURCE_ID}", "SK": "DISCOVERY"}


def jobicy_posting(job_id):
    if type(job_id) is not int or job_id <= 0:
        raise ValueError("Jobicy ID must be a positive integer")
    return {"PK": f"POSTING#jobicy.{job_id}", "SK": "META"}


def pending_discovery(posting_key):
    return {"GSI1PK": f"DISCOVERY#{SOURCE_ID}#PENDING", "GSI1SK": f"POSTING#{posting_key}"}
