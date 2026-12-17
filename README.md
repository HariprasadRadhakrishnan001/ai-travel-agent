# AI Travel Agent

A Streamlit app that uses LangGraph and a configurable language model to turn travel questions into searches. Results come from provider data and appear in tables. The app compares options and links to providers where available. Booking and payment take place with the provider.

## Features

- **Flights and hotels** use SerpAPI's Google Flights and Google Hotels engines, with prices requested in INR.
- **Bus and train searches** use SerpAPI's Omio engine on supported routes. Google Maps Directions through SerpAPI supplies schedules for supported Indian routes. Explicit Indian train fare and seat queries use RailRadar. Live fares and seat data depend on plan access and provider coverage.
- **Train results** list direct trains first and show the fastest returned transfer separately when applicable. Ask for “direct trains only” to hide transfers.
- **Search input** shows a loading indicator during requests and offers up to five recent questions from the current Streamlit session. Selecting a suggestion fills the input for review.
- **Email** sends a displayed flight or hotel itinerary through SMTP only when the user submits the email form.

## Run locally

Use Python **3.12** and install with pip. The pinned environment includes Streamlit, LangChain, LangGraph, the OpenAI-compatible client, SerpAPI, and python-dotenv. The search input ships as static HTML and JavaScript, so it needs no Node.js build.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

On macOS or Linux, use `python3.12 -m venv .venv` and replace `.\.venv\Scripts\python.exe` with `.venv/bin/python`. Create `.env` in the project root before running the app. Restart Streamlit after changing it.

### Environment variables

| Variable | Purpose |
| --- | --- |
| `SERPAPI_API_KEY` | Enables flight, hotel, bus, and SerpAPI-backed train searches. |
| `OLLAMA_MODEL` | Enables a local Ollama model, such as `llama3.2:3b`. The model must already be downloaded. |
| `OLLAMA_BASE_URL` | Defaults to `http://127.0.0.1:11434/v1`. |
| `TRAVEL_MODEL_PROVIDER` | Set to `ollama` to prefer configured Ollama over an OpenRouter key. |
| `OPENROUTER_API_KEY` | Selects hosted `openai/gpt-oss-120b:free` unless the provider is set to `ollama`. |
| `OPENAI_API_KEY` | Used for `gpt-4o` when neither OpenRouter nor Ollama is selected. |
| `RAILRADAR_API_KEY` | Enables Indian train fare and seat lookups. Live fare and seat endpoints require an eligible RailRadar plan. |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Optional SMTP username and password. Gmail uses an app password. |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS` | Optional SMTP settings. Defaults are `smtp.gmail.com`, `587`, and `1`. |
| `DEFAULT_FROM_EMAIL` | Optional sender address. Defaults to `EMAIL_HOST_USER`. |

Example local `.env` with Ollama running on the same machine or in a Docker container exposing port 11434.

```dotenv
SERPAPI_API_KEY=replace_with_your_key
TRAVEL_MODEL_PROVIDER=ollama
OLLAMA_MODEL=llama3.2:3b
OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
```

Try “Find flights from Chennai to Singapore tomorrow” or “Find hotels in Mayiladuthurai for one adult tomorrow night.” For a train fare, try “Check SL fare for train 12693 from Chennai Egmore to Tuticorin tomorrow.”

## Deploy on Streamlit Community Cloud

1. Push the project to a GitHub repository Community Cloud can access. Include `app.py`, `agents/`, `travel_input/`, `static/marina-bay.png`, `.streamlit/config.toml`, `requirements.txt`, and `requirement.txt`. Keep `.env`, `.streamlit/secrets.toml`, and the local virtual environment out of Git.
2. Sign in to [Streamlit Community Cloud](https://share.streamlit.io/) with your GitHub account. Choose **Create app** and then **Yup, I have an app**.
3. Select the repository and branch, and enter `app.py` as the main file. Optionally choose an app subdomain.
4. Open **Advanced settings**, choose **Python 3.12**, and paste the TOML below into **Secrets**. Keep these keys at the top level so they are available as environment variables. Replace the placeholders with your real keys.

   ```toml
   SERPAPI_API_KEY = "replace_with_your_key"
   OPENROUTER_API_KEY = "replace_with_your_key"
   # RAILRADAR_API_KEY = "replace_with_your_key"
   ```

   For OpenAI instead of OpenRouter, omit `OPENROUTER_API_KEY` and set `OPENAI_API_KEY`. Add the SMTP settings only if you intend to enable itinerary email. Community Cloud runs on a separate host, so its localhost cannot reach Ollama running on your PC.
5. Save the settings and select **Deploy**. Check the logs during the first build. When the `.streamlit.app` URL opens, run a search and submit a second query to check the loading indicator and recent suggestions.
6. To rotate a key later, update it in the deployed app's **Settings → Secrets**. Reboot the app from its management menu if needed.

[Streamlit Community Cloud deployment](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy) · [Streamlit secrets management](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management)

## License

[MIT](LICENSE)
