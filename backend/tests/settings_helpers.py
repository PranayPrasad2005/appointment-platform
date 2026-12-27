"""What every environment except development must set, besides its email provider."""
SECRETS = {"jwt_secret": "x" * 40, "unsubscribe_secret": "y" * 40, "api_public_url": "https://api.example.com",
           "operator_email": "ops@example.com"}
SECRETS_ENV = {name.upper(): value for name, value in SECRETS.items()}
