"""Every route prod serves is classified: can its answer show a meme (#343)? A new route fails here until someone decides.

CAN_SHOW_A_MEME: the handler must answer about a hidden image as it does about an unknown one, or leave it out. The
query behind it applies `repository.hidden_images.not_hidden`; the comment names what covers it
(`serving` = tests/integration/test_hidden_images_serving.py)."""
from Backend.app.stage_policy import DEV_ONLY, ROUTE_POLICY

CAN_SHOW_A_MEME = {
    ("GET", "/api/images"),                                  # serving: browse, search and facets
    ("GET", "/api/images/trending"),                         # serving: trending, all time and 30 days
    ("GET", "/api/images/{image_id}"),                       # serving: get_filename
    ("GET", "/api/images/{image_id}/similar"),               # serving: the four sources, source and candidates
    ("GET", "/api/images/{image_id}/descriptions"),          # serving: get_descriptions
    ("GET", "/api/images/meme/{image_id}"),                  # serving: get_status
    ("GET", "/api/images/meme/{image_id}/popularity"),       # serving: get_popularity
    ("GET", "/api/images/meme/{image_id}/impressions"),      # serving: get_status
    ("GET", "/api/images/meme/{image_id}/saves"),            # serving: get_status
    ("POST", "/api/images/meme/{image_id}/saves"),           # serving: get_status
    ("GET", "/api/share/{image_id}"),                        # serving: get_share_info
    ("GET", "/api/recommendations"),                         # serving: recommendations
    ("GET", "/api/concepts/for-image"),                      # serving: top_concepts_for_image
    ("GET", "/api/concepts/top-images"),                     # serving: top_images_for_concept
    ("POST", "/api/meme-from-text/search"),                  # serving: candidates and cached candidates
    ("POST", "/api/contributions/notes"),                    # serving: get_status (the image must be active)
    ("POST", "/api/contributions/flags"),                    # serving: get_status, duplicateOf too
    ("GET", "/api/contributions/context/{image_id}"),        # serving: get_status
    ("GET", "/api/contributions/mine"),                      # keeps the caller's row, imageUrl null
    ("POST", "/api/contributions/{contribution_id}/withdraw"),  # answers the caller's row, imageUrl null
    ("GET", "/api/hidden-images"),                           # the admin list of hidden memes: the one place that names them
    ("GET", "/api/hidden-images/{image_id}/image"),          # the deliberate exception: admins see what they hid
}

CANNOT = {
    ("GET", "/api/auth/login/google"), ("GET", "/api/auth/callback/google"), ("POST", "/api/auth/token/google"),
    ("GET", "/api/auth/nonce"), ("POST", "/api/auth/logout"), ("GET", "/api/auth/me"),
    ("GET", "/api/people/users"), ("GET", "/api/people/invites"), ("POST", "/api/people/invites"),
    ("POST", "/api/people/invites/{invite_id}/revoke"), ("POST", "/api/people/users/{user_id}/role"),
    ("POST", "/api/people/users/{user_id}/disable"), ("POST", "/api/people/users/{user_id}/enable"),
    ("POST", "/api/people/users/{user_id}/revoke-sessions"),
    ("POST", "/api/contributions/uploads"),                  # new files, not yet memes
    ("POST", "/api/telemetry/pageview"), ("POST", "/api/bug-reports"),
    ("GET", "/api/concepts"), ("GET", "/api/concepts/{concept_id}"),  # names only
    ("GET", "/api/diagnostics/capabilities"), ("GET", "/api/diagnostics/health"),
    ("POST", "/api/history/{search_id}/not-found"),
    ("GET", "/api/meme-from-text/taxonomy"),
    ("GET", "/health"),
    ("POST", "/api/images/meme/{image_id}/hide"), ("POST", "/api/images/meme/{image_id}/unhide"),  # 204, no body
}


def test_every_served_route_is_classified():
    served = {key for key, verdict in ROUTE_POLICY.items() if verdict != DEV_ONLY}
    assert served - CAN_SHOW_A_MEME - CANNOT == set(), "new route: can its answer show a meme? (see the module docstring)"
    assert (CAN_SHOW_A_MEME | CANNOT) - served == set(), "classified but no longer served"
    assert CAN_SHOW_A_MEME & CANNOT == set()
