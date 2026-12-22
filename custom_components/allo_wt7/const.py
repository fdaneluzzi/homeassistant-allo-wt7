"""Constants for the Intelbras Allo wT7 integration."""

from __future__ import annotations

DOMAIN = "allo_wt7"
PLATFORMS = ["button", "event", "camera", "image", "media_player", "sensor"]

MANUFACTURER = "Intelbras"
MODEL = "Allo wT7"

# --- Allo Plus protocol constants
# Cloud
CLOUD_HOST = "intelbras-4.qvcloud.net"
CLOUD_PORT = 443
ENVELOPE_FLAG = "tdkcloud"
ENVELOPE_VERSION = "v1.24"
OEM_ID = "A0077,G0077"
APP_ID = "4077"
CLIENT_TYPE = 3
USER_AGENT = "okhttp/3.12.13"

# LAN video (direct TCP, Quvii tdkcloud / AES-256)
STREAM_PORT = 34567
VIDEO_CHANNEL = 1      # doorbell camera channel
VIDEO_STREAM = 2       # 2 = lower-bandwidth substream; 1 = main/high-res
RTSP_BASE_PORT = 8554  # local RTSP server the camera entity exposes to HA

# LAN
LAN_USERNAME = "adminapp2"
LAN_SECURITY = "username"
LAN_PASSWORDENCODE = "1"
LAN_CGI_PATH = "/tdkcgi"

# --- Config flow / options keys
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_UNLOCK_PIN = "unlock_pin"
CONF_REQUIRE_PIN = "require_pin"
CONF_MONITOR_IP = "monitor_ip"
CONF_OAC_CACHE_TTL = "oac_cache_ttl_s"
CONF_MAX_UNLOCKS_PER_HOUR = "max_unlocks_per_hour"
CONF_MIN_SECONDS_BETWEEN_UNLOCKS = "min_seconds_between_unlocks"
CONF_REQUEST_TIMEOUT = "request_timeout_s"
CONF_MONITOR_RETRY_DELAY = "monitor_retry_delay_s"
CONF_DOOR1_NAME = "door1_name"
CONF_DOOR2_ENABLED = "door2_enabled"
CONF_DOOR2_NAME = "door2_name"

# --- Defaults
DEFAULT_OAC_CACHE_TTL = 12 * 3600  # 12h
DEFAULT_MAX_UNLOCKS_PER_HOUR = 12
DEFAULT_MIN_SECONDS_BETWEEN_UNLOCKS = 3
DEFAULT_REQUEST_TIMEOUT = 10.0
DEFAULT_MONITOR_RETRY_DELAY = 10.0
DEFAULT_REQUIRE_PIN = True
DEFAULT_DOOR1_NAME = "Porta social"
DEFAULT_DOOR2_NAME = "Portão garagem"

# --- Cloud result codes (in <result> tag)
CLOUD_RESULT_OK = ("0", "100")
CLOUD_RESULT_BAD_CREDENTIALS = "100100003"
CLOUD_RESULT_ACCOUNT_LOCKED = "100100009"
CLOUD_RESULT_ACCOUNT_NOT_FOUND = "100100010"

# --- LAN error codes (in <error> tag)
LAN_ERROR_OK = "0"
LAN_ERROR_COMMAND_UNKNOWN = "-1"
LAN_ERROR_WRONG_PIN = "-3"
LAN_ERROR_NOT_SUPPORTED = "-10"
LAN_ERROR_NO_STORAGE = "-15"
LAN_ERROR_AUTH_INVALID = "401"

# --- Doorbell
CONF_DOORBELL_ENABLED = "doorbell_enabled"
CONF_DOORBELL_POLL_INTERVAL = "doorbell_poll_interval_s"
CONF_DOORBELL_SESSION_REFRESH = "doorbell_session_refresh_s"
DEFAULT_DOORBELL_ENABLED = True
DEFAULT_DOORBELL_POLL_INTERVAL = 2.0
DEFAULT_DOORBELL_SESSION_REFRESH = 30.0
EVENT_DOORBELL_RING = f"{DOMAIN}_doorbell_ring"

# --- Auxiliary cameras (extra cameras wired to the wT7's channels)
# Some wT7 units drive extra cameras on their own channels (e.g. a camera
# wired to the monitor's jumper input). Those appear in the Allo Plus app as
# "camera 2/3/4" and are reachable over the same LAN video protocol by channel
# id. They are opt-in: by default none is exposed, so a unit without extra
# cameras gets no dead/blank entity. The user enables the ones they have in
# the integration's options.
CONF_AUX_CAMERA_CHANNELS = "aux_camera_channels"
AUX_CAMERA_CHANNELS = (2, 3, 4)  # channels selectable as auxiliary cameras
DEFAULT_AUX_CAMERA_CHANNELS: list[str] = []

# --- Services
SERVICE_OPEN_DOOR = "open_door"
SERVICE_SEND_AUDIO = "send_audio"
ATTR_MEDIA_CONTENT_ID = "media_content_id"
ATTR_LOCK_NUMBER = "lock_number"
ATTR_REASON = "reason"

# Live talk (microphone -> door speaker). Speaking at the door is restricted to
# Home Assistant administrators unless this option is turned on.
CONF_LIVE_TALK_ALLOW_USERS = "live_talk_allow_non_admin"
DEFAULT_LIVE_TALK_ALLOW_USERS = False
