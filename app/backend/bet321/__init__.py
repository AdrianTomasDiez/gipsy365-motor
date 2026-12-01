from pathlib import Path

from dotenv import load_dotenv

# override=False: las variables ya puestas (p. ej. DATABASE_URL en los tests) mandan sobre el .env
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
