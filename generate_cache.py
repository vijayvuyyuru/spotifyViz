"""Generate a spotipy .cache file by running the OAuth flow."""

import argparse
import spotipy
from spotipy.oauth2 import SpotifyOAuth

SCOPES = [
    "user-read-currently-playing",
    "user-read-playback-state",
    "user-read-private",
]

def main():
    parser = argparse.ArgumentParser(description="Generate a Spotify OAuth .cache file")
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--client-secret", required=True)
    parser.add_argument("--redirect-uri", default="https://example.com")
    parser.add_argument("--cache-path", default=".cache", help="Output path for the cache file")
    args = parser.parse_args()

    auth_manager = SpotifyOAuth(
        client_id=args.client_id,
        client_secret=args.client_secret,
        redirect_uri=args.redirect_uri,
        scope=SCOPES,
        cache_path=args.cache_path,
        open_browser=True,
    )

    # With a remote redirect URI, we need to manually paste the URL back
    auth_url = auth_manager.get_authorize_url()
    print(f"\nOpen this URL in your browser:\n{auth_url}\n")
    print("After approving, you'll be redirected to example.com.")
    print("Copy the FULL URL from your browser's address bar and paste it here.\n")
    response_url = input("Paste the redirect URL: ").strip()

    code = auth_manager.parse_response_code(response_url)
    auth_manager.get_access_token(code)

    sp = spotipy.Spotify(auth_manager=auth_manager)
    user = sp.current_user()
    print(f"Authenticated as: {user['display_name']} ({user['id']})")
    print(f"Cache saved to: {args.cache_path}")

if __name__ == "__main__":
    main()
