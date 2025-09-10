Execution Instructions:

- Install PostgreSQL: https://www.enterprisedb.com/downloads/postgres-postgresql-downloads
- Use `psql -U postgres` and login with the password you set during the installation
- Run `CREATE DATABASE travelnow;` then `\c travelnow` to connect and run all commands in `schema.sql`
- Exit with Ctrl+C
- Install python 3.13: https://www.python.org/downloads
- Install all dependencies with `py -m pip install -r requirements.txt`
- Additionally, you need to execute `playwright install chromium` after installing dependencies. 
- Log-in to openai: https://auth.openai.com/log-in
- Add credit to balance (5 EUR should be ok): https://platform.openai.com/settings/organization/billing/overview
- Copy it and save it somewhere
- Log-in to duffel: https://app.duffel.com/sign-in
- Create a team: https://app.duffel.com/create-team
- Create a new API token: https://app.duffel.com/c537ccbd8acad345c87164d/test/developers/tokens
- Copy it and save it somewhere
- Modify `__main__.py` and replace all the `...` assignments with your api tokens.
- For `DATABASE_STR`, you should probably use `postgresql://postgres:postgres@localhost:5432/travelnow?sslmode=disable`
- Finally, use `fastapi dev api/__main__.py` to connect and visit http://127.0.0.1:8000/docs for the playground
