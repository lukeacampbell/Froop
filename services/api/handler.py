"""WEB-T01: the Lambda entry point. Mangum passes the API Gateway event to the app."""
from mangum import Mangum

from froop_api.app import create_app

app = create_app()
handler = Mangum(app, lifespan="off")
