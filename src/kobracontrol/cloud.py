"""Anycubic Cloud, opt-in (Settings > Anycubic Cloud): for printers without a LAN mode (the Kobra 2 series) and for
anyone who keeps LAN mode off. Free of the `orca` module.

  Account          the signed-in account: tokens in cloud.json in the storage folder (0600, never logged), the signed
                   HTTP API, the cloud MQTT login.
  CloudConnection  one cloud printer, with the surface service.py uses on connection.Connection: status from the
                   account's MQTT reports and a slow REST poll, `printer` a CloudPrinter.
  CloudPrinter     what jobs.py and service.py call on kobra.Printer: upload, print, pause, resume and stop are REST
                   orders, each after a fresh look at the printer and its job. The Files tab lists, prints and deletes
                   the account's cloud files and the printer's own and USB files (orders 101-104: the lists come back
                   on the account's MQTT). The ACE takes REST orders too, as hass-anycubic_cloud sends them (verified
                   there on a Kobra 3 Combo with an ACE Pro): loading and unloading filament, a slot's material and
                   colour, auto-feed and drying. During a print (running or paused), order 6 changes the nozzle and bed
                   targets, the part fan and the speed mode. Drying and order 6 are off until they are confirmed on a
                   real printer (DRYING_ENABLED, PRINT_SETTINGS_ENABLED). The light is order 1233 (its type
                   UNVERIFIED, and the cloud reports no light state). Nothing else is sent: no moves, no heating or fan while idle (the
                   cloud has no order for them), no printer setting (the camera: cloud_camera.py). The cloud reports no remaining
                   filament for ACE slots: box_report leaves it unknown. The connection itself sends one read-only order,
                   1206 (BOX_INFO_ORDER): the printer answers it with its spool holder and ACE slots over MQTT.

Ported from two MIT-licensed projects; their copyright and permission notices are in NOTICE.md:
  OrcaSlicer plugin "OrcaCubic" (https://github.com/cathome1/OrcaCubic), Copyright (c) 2026 cathome1: the request
    signature (orcacubic/auth.py) and the MQTT login with RSA PKCS#1 v1.5 done with pow() (orcacubic/mqtt_client.py).
  OrcaSlicer plugin "anycubic-plugin" (https://github.com/Bob-41/anycubic-plugin), Copyright (c) 2026 Anycubic Cloud
    Print Contributors: the token exchange, the token found in Anycubic Slicer Next's logs, the broker's CA with
    verified TLS, the upload (lock, PUT, claim, unlock), the order ids, and the look at the printer and its active job
    right before every order (plugin/plugin.py, mqtt_auth_protocol.md).
Neither G-code rewriting (OrcaCubic) nor a fall-back to "the first online printer" is taken: the G-code goes as sliced,
and only the printer the user chose is ever used.

Sign-in without Anycubic Slicer Next (AUTH_HOST): the browser signs in at Anycubic's Casdoor page with Slicer Next's
client id and the registered https://login redirect; the pasted address's code goes to getoauthToken. Facts from
Slicer Next's own files (cloud_profile.ini, libcloud_sdk_cpp) and Casdoor (Apache-2.0); no code taken.

Nothing here talks to Anycubic until the user turns the cloud on and signs in. The API, the broker and the S3 upload
hosts are the only ones contacted."""

import base64
import dataclasses
import hashlib
import http.client
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.parse
import uuid
from collections import Counter

import certs
import cloudlink
import connection
import diagnostics
import filelock
import kobra
import profiles
import rinkhals
from i18n import lazy, tr

HOST_PREFIX = "cloud:"          # Target.host of a cloud printer: "cloud:<printer id>"
API_HOST, API_ROOT = "cloud-universe.anycubic.com", "/p/p/workbench/api"
MQTT_HOST, MQTT_PORT = "mqtt-universe.anycubic.com", 8883
# The S3 hosts upload URLs point to (Bob-41's permission list); OrcaSlicer is asked about them when the cloud is on.
UPLOAD_HOSTS = ("workbentch.s3.us-east-2.amazonaws.com", "workbench.s3.us-east-2.amazonaws.com")
# Where a job's picture (current_project.img) is (live check 2026-12-07): read only, for the Printers tab's cloud cards.
IMAGE_HOSTS = ("cloud-slice-prod.s3.us-east-2.amazonaws.com",)
# Anycubic Slicer Next's request-signing pair: static strings in its libcloud_sdk_cpp, the same in every copy (also in
# OrcaCubic, Bob-41 and hass-anycubic_cloud). Anycubic can change them, and then every third-party client stops.
APP_ID, APP_SECRET = "f9b3528877c94d5c9c5af32245db46ef", "0cf75926606049a3937f56b0373b99fb"
APP_VERSION, DEVICE_TYPE = "2.0.0.3", "pcf"
# The broker's public key: the MQTT password is the token encrypted with it (both references carry the same bytes).
BROKER_KEY = ("MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAn2Kpx1AzT2Df1kf1MImTdqCgq5JDGdFTMw/Mx4TN6+oYUQyVUcSs8j+EPFla"
              "Cja7t9nXoNLrfS26PwdDzJEt+wVDCdoWvNxuie+0w2Zk8lpRHn76z+waTONO3OLaneWe0xINNMtAqmuV0w2HSoNmvrLqJ7iO8moNeUO92fHU"
              "AnwkrNCtKeWpB80DLdVJBZRUeiL7KKH+7ud343KcfWLpC5cj9RyZYVCEShwY9/tPN40Jg+jk43JiFbu5ruAMPuUWn5Iy/6ENnyBKk21uYxED"
              "3y/OKNVJyl8+fZMgZriCzIP2YsU52O7nbr2iWytA1a1ZTIyiUPpGYQSYY8PSV7vwxwIDAQAB")
# The account sign-in in the browser: Anycubic's Casdoor with Anycubic Slicer Next's client id
# (Resources/cloud/cloud_profile.ini casdoor_*_en) and "https://login", a redirect registered for it next to
# acnext://login (the public /api/get-app-login lists both). The page it lands on can't load (no such site, and no
# certificate for it, so the browser sends nothing there); the user pastes its address, and its code goes to the
# workbench like Slicer Next's (libcloud_sdk_cpp CloudClient::accessToken: GET getoauthToken?code=). The code is
# single-use and lives 5 minutes (Casdoor). A loopback redirect to 127.0.0.1 is not registered, so it can't be caught.
AUTH_HOST, AUTH_PATH = "uc.makeronline.com", "/login/oauth/authorize"
CLIENT_ID, LOGIN_REDIRECT = "b269a3136d26ac6488bb", "https://login"
OAUTH_CODE = re.compile(r"(?:^|[?&#\s])code=([A-Za-z0-9_-]{4,200})(?=$|[&#\s])")
BARE_CODE = re.compile(r"[A-Za-z0-9_-]{12,200}")   # the code alone, copied out of the address
OAUTH_STATE = re.compile(r"(?:^|[?&#\s])state=([^&#\s]*)")
TOKEN_FILE = "cloud.json"
SESSION_ENDED = lazy("Anycubic Cloud ended this session (the account signed in somewhere else) and Kobra Control "
                     "could not renew it. Sign in again under Settings > Anycubic Cloud.")
BROKER_REFUSED = lazy("Anycubic Cloud did not accept this sign-in for the printer's live status (code %s). Sign in again "
                      "under Settings > Anycubic Cloud.")
NO_EMAIL = lazy("Anycubic Cloud gave no email address for this account, and the printer's live status needs one. Save "
                "the diagnostics under Settings > General and send them with a report.")
SIGN_IN_ENDED = lazy("Your Anycubic sign-in has ended. Sign in again under Settings > Anycubic Cloud.")
INVALID_TOKEN = 10001           # the workbench token was rotated (a sign-in elsewhere): Account.call renews it once
# At most RENEW_LIMIT automatic renewals in RENEW_WINDOW s. Each renewal is a sign-in that rotates the session of any
# other app on the account (Anycubic Slicer Next, the phone app), and theirs rotates ours: renewing without end logs
# that app out over and over and can trip Anycubic's rate limits. One sign-in elsewhere costs one renewal (threads and
# printers hit by it share it), so 3 an hour leaves room for the odd sign-in while a tug-of-war, which renews on every
# 15 s poll, stops within a minute. Then the session shows as ended (SESSION_ENDED) until the user signs in again.
RENEW_LIMIT, RENEW_WINDOW = 3, 3600.0
# The REST errors that end a cloud printer's MQTT session: the cloud refused the session for good, or the printer is
# offline or gone. A timeout, a 5xx page or any other refusal keeps it; the next poll reads again.
UPLOAD_TTL = 900.0   # s an upload is what a print of its name starts (jobs.PENDING_TTL is shorter)
ENDS_SESSION = {INVALID_TOKEN, "signed_out", "offline", "gone"}
# Errors that are a state, not a fault: the printer is off or asleep, or the cloud or the broker can't be reached for a
# moment. The page shows the printer offline, calmly, and the loop keeps trying quietly (connection.Connection.offline).
QUIET = {"offline", "unreachable"}
ACTIVE = {1, 4, 5, 6, 7}        # project print_status of a job that has not ended (Bob-41: ACTIVE_PROJECT_STATES)
PROJECTS = 100                  # newest account jobs read for the active ones (hass-anycubic_cloud reads up to 2000)
PRINTING = 1                    # ... the only one pause and resume apply to; paused = pause != 0
# getPrinters is_printing: 2 while the printer runs a job (hass-anycubic_cloud AnycubicPrinter.is_busy)
BUSY = 2
MISS_AGAIN = 300.0              # s before a busy printer's job that was not found is looked for again
ORDERS = {"print": 1, "pause": 2, "resume": 3, "stop": 4}
SEND_ORDER = "/work/operation/sendOrder"
# Which print options each model takes over the cloud (Anycubic Slicer Next 2.0.0.7: CloudClient::PrintOptions, GET with
# an empty body; RemotePrintingDialog::SetFunctionObj reads option[].name). Not yet verified live on a printer.
PRINT_OPTIONS_PATH = "/v2/device/getPrintOption"
PRINT_OPTIONS_TTL = 3600.0      # s an account's answer is kept (per sign-in)
PRINT_OPTIONS_RETRY = 300.0     # s before a connection asks again after a failure
# option name in that answer -> the info/report feature it switches on for a cloud printer (ai_detect, dry_mode: never)
CLOUD_PRINT_OPTIONS = {"auto_leveling": "auto_leveling_support",
                       "vibration_compensation": "vibration_compensation_support",
                       "flow_calibration": "flow_calibration_support", "camera_timelapse": "camera_timelapse_support"}
# ACE orders (hass-anycubic_cloud const/enums.py AnycubicOrderID)
DRY_ORDER, FEED_ORDER, SLOT_ORDER, AUTO_FEED_ORDER = 1207, 1208, 1211, 1212
# Read only: asks the printer for its boxes, answered on the account's MQTT as multiColorBox/report (Anycubic Slicer
# Next's Workbench, http_getInfoMultiColorBox). UNVERIFIED live on a Kobra X with an ACE Pro.
BOX_INFO_ORDER = 1206
BOX_QUERY_EVERY = 60.0          # s between those
# hass-anycubic_cloud const/enums.py AnycubicOrderID: PRINT_SETTINGS, SET_LIGHT_STATUS
SETTINGS_ORDER, LIGHT_ORDER = 6, 1233
# The light's type: 3, the camera light, as the LAN sends it (kobra.Printer.set_light). UNVERIFIED over the cloud:
# hass-anycubic_cloud's _send_order_set_light_status (unused work in progress) defaults to type 1.
LIGHT_TYPE = 3
# The printer's own files (hass-anycubic_cloud api/functions.py _send_order_list_local_files and friends): place ->
# (list order, its file/report action, delete order, print filetype). The list comes back on the account's MQTT as
# file/report with that action, state "done", data.records (data_models/printer.py _process_mqtt_update_file).
PLACES = {"printer": (103, "listLocal", 104, 1), "usb": (101, "listUdisk", 102, 2)}
FILE_LIST_WAIT = 15.0           # s for that report
# hass-anycubic_cloud subscribes to the printer's app topic as well as +/public (api/mqtt.py
# _build_mqtt_printer_subscription); which of them carries these answers is UNVERIFIED, so the session takes both.
APP_TOPIC = "anycubic/anycubicCloud/v1/printer/app/%s/%s/#"
RETRACT = 2                     # feed_status type: 1 feed, 2 retract, 3 finish (AnycubicFeedType)
VERB = {"pause": "pausing", "resume": "resuming", "stop": "stopping"}
NO_FILE_TRIES, NO_FILE_WAIT = 3, 3.0   # a fresh upload can answer "No file found" for a few seconds (Bob-41)
REST_EVERY = 15.0               # s between REST status polls; MQTT reports arrive in between
MAX_BODY = 4 << 20
CLOUD_FILES = 100               # raw rows per cloud storage page, including non-G-code files
CLOUD_FILE_PAGES = 20           # refuse an unbounded or truncated list, even for name-only native requests
JWT = re.compile(r"eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
LOG_TOKEN = re.compile(rb"id_token=(eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)")

NO_CODE = lazy("that is not the address Anycubic's sign-in ended on: sign in at Anycubic, then copy the whole address of "
                "the page that can't open (it starts with https://login/?code=) and paste it here")
OTHER_SIGN_IN = lazy("that address is from an earlier sign-in: sign in at Anycubic again and paste the new address")
CODE_REFUSED = lazy("Anycubic did not take this sign-in (%s): it lasts 5 minutes and works once; sign in at Anycubic again")
NOT_SIGNED_IN = lazy("not signed in to Anycubic Cloud: sign in under Settings > Anycubic Cloud")
NOT_ON_CLOUD = lazy("this is not available over Anycubic Cloud; nothing was sent")
INCOMPLETE_FILES = lazy("The cloud file list is incomplete. Refresh the list before continuing.")
FILE_CHANGED = lazy("The file changed. Select it again and check the details.")
OFFLINE = lazy("%s is offline on Anycubic Cloud")
NOT_ON_ACCOUNT = lazy("printer %s is not on this Anycubic account any more")
IS_BUSY = lazy("%s is already printing; nothing was sent")
NO_JOB = lazy("there is no print running on %s; nothing was sent")
ONLY_PRINTING = lazy("over Anycubic Cloud, temperatures, the fan and the speed change only during a print; nothing was sent")
SETTINGS_OFF = lazy("over Anycubic Cloud, temperature, fan and speed changes are off until they are confirmed on a real printer; "
                    "nothing was sent")
DRYING_OFF = lazy("over Anycubic Cloud, ACE drying is off until it is confirmed on a real printer; nothing was sent")
# Order 6 (nozzle and bed targets, part fan, speed mode during a print) and starting an ACE drying (order 1207) heat
# the printer, and neither is confirmed on a real printer yet: off until they are. The code stays; True turns it on.
PRINT_SETTINGS_ENABLED = False
DRYING_ENABLED = False

# Anycubic's root CA ("AC Root CA", valid until 2123; Bob-41 tls/ca.pem): the broker's certificate is verified.
CA_PEM = """-----BEGIN CERTIFICATE-----
MIIECDCCAvCgAwIBAgIBATANBgkqhkiG9w0BAQsFADCBmzELMAkGA1UEBhMCQ04x
EjAQBgNVBAgMCUd1YW5nZG9uZzERMA8GA1UEBwwIU2hlbnpoZW4xETAPBgNVBAoM
CEFueWN1YmljMREwDwYDVQQLDAhBbnljdWJpYzETMBEGA1UEAwwKQUMgUm9vdCBD
QTEqMCgGCSqGSIb3DQEJARYbYW55Y3ViaWNfY2xvdWRAYW55Y3ViaWMuY29tMCAX
DTIzMDcxMjA2NDgwNVoYDzIxMjMwNzEzMDY0ODA1WjCBmzELMAkGA1UEBhMCQ04x
EjAQBgNVBAgMCUd1YW5nZG9uZzERMA8GA1UEBwwIU2hlbnpoZW4xETAPBgNVBAoM
CEFueWN1YmljMREwDwYDVQQLDAhBbnljdWJpYzETMBEGA1UEAwwKQUMgUm9vdCBD
QTEqMCgGCSqGSIb3DQEJARYbYW55Y3ViaWNfY2xvdWRAYW55Y3ViaWMuY29tMIIB
IjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAn2Kpx1AzT2Df1kf1MImTdqCg
q5JDGdFTMw/Mx4TN6+oYUQyVUcSs8j+EPFlaCja7t9nXoNLrfS26PwdDzJEt+wVD
CdoWvNxuie+0w2Zk8lpRHn76z+waTONO3OLaneWe0xINNMtAqmuV0w2HSoNmvrLq
J7iO8moNeUO92fHUAnwkrNCtKeWpB80DLdVJBZRUeiL7KKH+7ud343KcfWLpC5cj
9RyZYVCEShwY9/tPN40Jg+jk43JiFbu5ruAMPuUWn5Iy/6ENnyBKk21uYxED3y/O
KNVJyl8+fZMgZriCzIP2YsU52O7nbr2iWytA1a1ZTIyiUPpGYQSYY8PSV7vwxwID
AQABo1MwUTAdBgNVHQ4EFgQUJZA6qRREX697ta0fYDWzSrYKxyIwHwYDVR0jBBgw
FoAUJZA6qRREX697ta0fYDWzSrYKxyIwDwYDVR0TAQH/BAUwAwEB/zANBgkqhkiG
9w0BAQsFAAOCAQEALPq1pVM6KjsJJx2Dk12JEN3AdYjj6oBKTBOYm1GvuuY+zN/a
ZTCuNADJQHg/UUypx5ZygJudIkDcLLmYPv99C+kNacbPIl6BqUQUEo4qNuxHqvCT
d48HMO6dngGY98pjBzHfHUH25LLAb0I/BqIx++XgZK/u7hea7xOkcBi11gpSplnj
Bzf3h7gl9iGr+FEAWmZAKVyNXZ9tMsf5AEJVgfaDG6UXyPKeMhO6zVC58quArL5r
LXVIJknBKbtnQ9n3qqExNyBWsvkQxgD+o07rZzdehnExZ5+LjeF6ktyP0e7BgFqW
mqBFWhzKUShFFw+6tjt9piDil2agec2b2JEEuA==
-----END CERTIFICATE-----
"""
# The public roots behind the HTTPS hosts, added to the system's own (https_tls_context): Certum Trusted Network CA
# (API_HOST), Amazon Root CA 1 and Starfield Services Root Certificate Authority - G2 (the S3 hosts). Python on Windows
# reads only the roots Windows has already cached and never makes it fetch one; a Linux AppImage or Flatpak may find none.
HTTPS_CA_PEM = """-----BEGIN CERTIFICATE-----
MIIDuzCCAqOgAwIBAgIDBETAMA0GCSqGSIb3DQEBBQUAMH4xCzAJBgNVBAYTAlBM
MSIwIAYDVQQKExlVbml6ZXRvIFRlY2hub2xvZ2llcyBTLkEuMScwJQYDVQQLEx5D
ZXJ0dW0gQ2VydGlmaWNhdGlvbiBBdXRob3JpdHkxIjAgBgNVBAMTGUNlcnR1bSBU
cnVzdGVkIE5ldHdvcmsgQ0EwHhcNMDgxMDIyMTIwNzM3WhcNMjkxMjMxMTIwNzM3
WjB+MQswCQYDVQQGEwJQTDEiMCAGA1UEChMZVW5pemV0byBUZWNobm9sb2dpZXMg
Uy5BLjEnMCUGA1UECxMeQ2VydHVtIENlcnRpZmljYXRpb24gQXV0aG9yaXR5MSIw
IAYDVQQDExlDZXJ0dW0gVHJ1c3RlZCBOZXR3b3JrIENBMIIBIjANBgkqhkiG9w0B
AQEFAAOCAQ8AMIIBCgKCAQEA4/t9o3K6wvDJFIf1awFO4W5AB7ptJ11/91sts1rH
UV+rpDKmYYe2bg+G0jACl/jXaVehGDldamR5xgFZrDwxSjh80gTSSyjoIF87B6LM
TXPb865Px1bVWqeWifrzq2jUI4ZZJ88JJ7ysbnKDHDBy3+Ci6dLhdHUZvSqeexVU
BBvXQzmtVSjF4hq79MDkrjhJM8x2hZ85RdKknvISjFH4fOQtf/WsX+sWn7Et0brM
kUJ3TCXJkDhv2/DM+44el1k+1WBO5gUo7Ul5E0u6SNsv+XLTOcr+H9g0cvW0QM8x
AcPs3hEtF10fuFDRXhmnad4HMyjKUJX5p1TLVIZQRan5SQIDAQABo0IwQDAPBgNV
HRMBAf8EBTADAQH/MB0GA1UdDgQWBBQIds3LB/8k9sXN7buQvOKEN0Z19zAOBgNV
HQ8BAf8EBAMCAQYwDQYJKoZIhvcNAQEFBQADggEBAKaorSLOAT2mo/9i0Eidi15y
sHhE49wcrwn9I0j6vSrEuVUEtRCjjSfeC4Jj0O7eDDd5QVsisrCaQVymcODU0HfL
I9MA4GxWL+FpDQ3Zqr8hgVDZBqWo/5U30Kr+4rP1mS1FhIrlQgnXdAIv94nYmem8
J9RHjboNRhx3zxSkHLmkMcScKHQDNP8zGSal6Q10tz6XxnboJ5ajZt3hrvJBW8qY
VoNzcOSGGtIxQbovvi0TWnZvTuhOgQ4/WwMioBK+ZlgRSssDxLQqKi2WF+A5VLxI
03YnnZotBqbJ7DnSq9ufmgsnAjUpsUCV5/nonFWIGUbWtzT1fs45mtk48VH3Tyw=
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIIDQTCCAimgAwIBAgITBmyfz5m/jAo54vB4ikPmljZbyjANBgkqhkiG9w0BAQsF
ADA5MQswCQYDVQQGEwJVUzEPMA0GA1UEChMGQW1hem9uMRkwFwYDVQQDExBBbWF6
b24gUm9vdCBDQSAxMB4XDTE1MDUyNjAwMDAwMFoXDTM4MDExNzAwMDAwMFowOTEL
MAkGA1UEBhMCVVMxDzANBgNVBAoTBkFtYXpvbjEZMBcGA1UEAxMQQW1hem9uIFJv
b3QgQ0EgMTCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBALJ4gHHKeNXj
ca9HgFB0fW7Y14h29Jlo91ghYPl0hAEvrAIthtOgQ3pOsqTQNroBvo3bSMgHFzZM
9O6II8c+6zf1tRn4SWiw3te5djgdYZ6k/oI2peVKVuRF4fn9tBb6dNqcmzU5L/qw
IFAGbHrQgLKm+a/sRxmPUDgH3KKHOVj4utWp+UhnMJbulHheb4mjUcAwhmahRWa6
VOujw5H5SNz/0egwLX0tdHA114gk957EWW67c4cX8jJGKLhD+rcdqsq08p8kDi1L
93FcXmn/6pUCyziKrlA4b9v7LWIbxcceVOF34GfID5yHI9Y/QCB/IIDEgEw+OyQm
jgSubJrIqg0CAwEAAaNCMEAwDwYDVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMC
AYYwHQYDVR0OBBYEFIQYzIU07LwMlJQuCFmcx7IQTgoIMA0GCSqGSIb3DQEBCwUA
A4IBAQCY8jdaQZChGsV2USggNiMOruYou6r4lK5IpDB/G/wkjUu0yKGX9rbxenDI
U5PMCCjjmCXPI6T53iHTfIUJrU6adTrCC2qJeHZERxhlbI1Bjjt/msv0tadQ1wUs
N+gDS63pYaACbvXy8MWy7Vu33PqUXHeeE6V/Uq2V8viTO96LXFvKWlJbYK8U90vv
o/ufQJVtMVT8QtPHRh8jrdkPSHCa2XV4cdFyQzR1bldZwgJcJmApzyMZFo6IQ6XU
5MsI+yMRQ+hDKXJioaldXgjUkK642M4UwtBV8ob2xJNDd2ZhwLnoQdeXeGADbkpy
rqXRfboQnoZsG4q5WTP468SQvvG5
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIID7zCCAtegAwIBAgIBADANBgkqhkiG9w0BAQsFADCBmDELMAkGA1UEBhMCVVMx
EDAOBgNVBAgTB0FyaXpvbmExEzARBgNVBAcTClNjb3R0c2RhbGUxJTAjBgNVBAoT
HFN0YXJmaWVsZCBUZWNobm9sb2dpZXMsIEluYy4xOzA5BgNVBAMTMlN0YXJmaWVs
ZCBTZXJ2aWNlcyBSb290IENlcnRpZmljYXRlIEF1dGhvcml0eSAtIEcyMB4XDTA5
MDkwMTAwMDAwMFoXDTM3MTIzMTIzNTk1OVowgZgxCzAJBgNVBAYTAlVTMRAwDgYD
VQQIEwdBcml6b25hMRMwEQYDVQQHEwpTY290dHNkYWxlMSUwIwYDVQQKExxTdGFy
ZmllbGQgVGVjaG5vbG9naWVzLCBJbmMuMTswOQYDVQQDEzJTdGFyZmllbGQgU2Vy
dmljZXMgUm9vdCBDZXJ0aWZpY2F0ZSBBdXRob3JpdHkgLSBHMjCCASIwDQYJKoZI
hvcNAQEBBQADggEPADCCAQoCggEBANUMOsQq+U7i9b4Zl1+OiFOxHz/Lz58gE20p
OsgPfTz3a3Y4Y9k2YKibXlwAgLIvWX/2h/klQ4bnaRtSmpDhcePYLQ1Ob/bISdm2
8xpWriu2dBTrz/sm4xq6HZYuajtYlIlHVv8loJNwU4PahHQUw2eeBGg6345AWh1K
Ts9DkTvnVtYAcMtS7nt9rjrnvDH5RfbCYM8TWQIrgMw0R9+53pBlbQLPLJGmpufe
hRhJfGZOozptqbXuNC66DQO4M99H67FrjSXZm86B0UVGMpZwh94CDklDhbZsc7tk
6mFBrMnUVN+HL8cisibMn1lUaJ/8viovxFUcdUBgF4UCVTmLfwUCAwEAAaNCMEAw
DwYDVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMCAQYwHQYDVR0OBBYEFJxfAN+q
AdcwKziIorhtSpzyEZGDMA0GCSqGSIb3DQEBCwUAA4IBAQBLNqaEd2ndOxmfZyMI
bw5hyf2E3F/YNoHN2BtBLZ9g3ccaaNnRbobhiCPPE95Dz+I0swSdHynVv/heyNXB
ve6SbzJ08pGCL72CQnqtKrcgfU28elUSwhXqvfdqlS5sdJ/PHLTyxQGjhdByPq1z
qwubdQxtRbeOlKyWN7Wg0I8VRw7j6IPdj/3vQQF3zCepYoUz8jcI73HPdwbeyBkd
iEDPfUYd/x7H4c7/I9vG+o1VTqkC50cRRj70/b17KSa7qWFiNyi2LSr2EIZkyXCn
0q23KXB56jzaYyWf/Wi3MOxw+3WKt21gZ7IeyLnp2KhvAotnDU0mV3HaIPzBSlCN
sSi6
-----END CERTIFICATE-----
"""
# Where Linux distributions keep their roots, for an OpenSSL built with another distribution's path.
LINUX_CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem",
                  "/etc/ssl/cert.pem")


class CloudError(kobra.KobraError):
    pass


def printer_id(host):
    """'cloud:123' -> '123'; '' for a LAN address."""
    pid = host[len(HOST_PREFIX):] if isinstance(host, str) and host.startswith(HOST_PREFIX) else ""
    return pid if pid.isascii() and pid.isdigit() else ""


# signing, tokens ----------------------------------------------------------------------------------------------------
def signature(ts, nonce, version=APP_VERSION):
    """XX-Signature: md5(id + ts + version + secret + nonce + id), upper-case hex as Anycubic Slicer Next sends
    (Bob-41 verified 27 of 27 captures; OrcaCubic's lower-case one works too, the server ignores the case)."""
    return hashlib.md5((APP_ID + ts + version + APP_SECRET + nonce + APP_ID).encode()).hexdigest().upper()


def signed_headers(token="", ts=None, nonce=None):
    ts = ts or str(int(time.time() * 1000))
    nonce = nonce or str(uuid.uuid4())
    out = {"Accept": "*/*", "Content-Type": "application/json; charset=UTF-8", "XX-Device-Type": DEVICE_TYPE,
           "XX-IS-CN": "0", "XX-LANGUAGE": "US", "XX-Nonce": nonce, "XX-Signature": signature(ts, nonce),
           "XX-Timestamp": ts, "XX-Version": APP_VERSION}
    if token:
        out["XX-Token"] = token
    return out


def jwt_claims(token):
    """The (unverified) payload of a JWT, {} when it is not one."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return claims if isinstance(claims, dict) else {}
    except (IndexError, ValueError, TypeError, AttributeError):
        return {}


def extract_token(text):
    """The JWT in pasted text (a bare token, a URL with id_token=..., quotes), else ""."""
    match = JWT.search(str(text or ""))
    return match.group(0) if match else ""


SLICER_NAMES = ("AnycubicSlicerNext", "Anycubic Slicer Next")
# The sign-in search walks Anycubic Slicer Next's whole data folders (the token is not always in log/: an S1 tester
# found it elsewhere under %APPDATA% / %LOCALAPPDATA%), within these bounds; the newest unexpired sign-in wins.
TOKEN_MAX_FILES, TOKEN_SCAN, TOKEN_MAX_DEPTH, TOKEN_MAX_SIZE, TOKEN_SECONDS = 4000, 20000, 8, 64 << 20, 15.0
TOKEN_SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg", ".webp", ".3mf", ".stl", ".step", ".stp",
                  ".obj", ".gcode", ".zip", ".gz", ".7z", ".dll", ".exe", ".so", ".dylib", ".ttf", ".otf", ".mp4"}
TOKEN_CHUNK, TOKEN_OVERLAP = 4 << 20, 8 << 10


def slicer_dirs(platform=None, env=None):
    """Anycubic Slicer Next's data folders on this computer (its logs, settings and caches below them)."""
    env = os.environ if env is None else env
    platform = platform or sys.platform
    home = env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~")
    if platform.startswith("win"):
        roots = [env.get(k) for k in ("APPDATA", "LOCALAPPDATA")]
    elif platform == "darwin":
        roots = [os.path.join(home, "Library", "Application Support"), os.path.join(home, "Library", "Caches")]
    else:
        roots = [env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), os.path.join(home, ".local", "share")]
    return [os.path.join(r, n) for r in roots if r for n in SLICER_NAMES]


def _token_files(dirs, denied, deadline):
    """Files under dirs worth reading, newest first: the newest TOKEN_MAX_FILES of at most TOKEN_SCAN looked at,
    TOKEN_MAX_DEPTH levels, no symlinked folders; refused folders are added to `denied`."""
    found = []
    for root in dirs:
        def refused(error):
            if isinstance(error, PermissionError):
                denied.append(error.filename or root)
        try:
            for folder, subdirs, names in os.walk(root, onerror=refused):
                if os.path.relpath(folder, root).count(os.sep) + 1 >= TOKEN_MAX_DEPTH:
                    subdirs[:] = []
                for name in names:
                    if len(found) >= TOKEN_SCAN or time.monotonic() > deadline:
                        break
                    if os.path.splitext(name)[1].lower() in TOKEN_SKIP_EXT:
                        continue
                    path = os.path.join(folder, name)
                    try:
                        st = os.stat(path)
                    except PermissionError:
                        denied.append(path)
                        continue
                    except OSError:
                        continue
                    if 0 < st.st_size <= TOKEN_MAX_SIZE:
                        found.append((st.st_mtime, path))
                else:
                    continue
                break   # the scan or time bound: every root stops here
        except PermissionError:   # OrcaSlicer's audit refuses the walk itself
            denied.append(root)
        if len(found) >= TOKEN_SCAN or time.monotonic() > deadline:
            break
    found.sort(reverse=True)
    return [path for _, path in found[:TOKEN_MAX_FILES]]


def _tokens_in(path):
    """The sign-ins in a file, read in TOKEN_CHUNK pieces. A match that reaches into the last TOKEN_OVERLAP bytes of a
    piece is only taken once the next piece is there, so a token across two pieces is never cut short."""
    with open(path, "rb") as f:
        buf = b""
        while True:
            data = f.read(TOKEN_CHUNK)
            buf += data
            limit = len(buf) if not data else len(buf) - TOKEN_OVERLAP
            keep = max(limit, 0)
            for m in LOG_TOKEN.finditer(buf):
                if m.end() > limit:
                    keep = min(keep, m.start())
                    break
                yield m.group(1).decode("ascii")
            if not data:
                return
            buf = buf[keep:]


def find_slicer_token(dirs=None, now=None, seconds=TOKEN_SECONDS):
    """The newest unexpired Anycubic account sign-in Anycubic Slicer Next wrote anywhere under its data folders (the
    id_token of its sign-in page), else "". Read only and bounded (TOKEN_*); the token is never logged. PermissionError
    when nothing was found and OrcaSlicer refused some of the reads: the caller says to allow them."""
    now = time.time() if now is None else now
    deadline = time.monotonic() + seconds
    best, best_exp, denied = "", 0, []
    for path in _token_files(dirs if dirs is not None else slicer_dirs(), denied, deadline):
        if time.monotonic() > deadline:
            break
        try:
            for token in _tokens_in(path):
                try:
                    exp = int(jwt_claims(token).get("exp") or 0)
                except (TypeError, ValueError):   # an exp that is not a whole number: not a usable sign-in
                    continue
                if exp > now and exp > best_exp:
                    best, best_exp = token, exp
        except PermissionError:
            denied.append(path)
        except OSError:
            continue
    if not best and denied:
        raise PermissionError(denied[0])
    return best


# MQTT login --------------------------------------------------------------------------------------------------------
def _der_int(der, i):
    """(int, next index) of the DER INTEGER at der[i]."""
    if der[i] != 0x02:
        raise ValueError("not an INTEGER")
    n, i = der[i + 1], i + 2
    if n & 0x80:
        size, n = n & 0x7F, int.from_bytes(der[i:i + (n & 0x7F)], "big")
        i += size
    return int.from_bytes(der[i:i + n], "big"), i + n


def rsa_public_key(b64):
    """(n, e) of a 2048-bit RSA SubjectPublicKeyInfo (base64 DER)."""
    der = base64.b64decode(b64)
    i = der.index(b"\x03\x82\x01\x0f\x00") + 5   # BIT STRING of the RSAPublicKey
    i += 4 if der[i + 1] == 0x82 else 3          # its SEQUENCE header
    n, i = _der_int(der, i)
    e, _ = _der_int(der, i)
    return n, e


def rsa_encrypt(message, key=None, random=os.urandom):
    """RSAES-PKCS1-v1_5 with the broker key, stdlib only (OrcaCubic's pow() form)."""
    n, e = key or rsa_public_key(BROKER_KEY)
    k = (n.bit_length() + 7) // 8
    pad = k - len(message) - 3
    if pad < 8:
        raise ValueError("message too long for the key")
    ps = bytearray()
    while len(ps) < pad:
        ps += bytes(b for b in random(pad) if b)
    em = b"\x00\x02" + bytes(ps[:pad]) + b"\x00" + message
    return pow(int.from_bytes(em, "big"), e, n).to_bytes(k, "big")


def mqtt_login(token, email, encrypt=rsa_encrypt):
    """(client_id, username, password) for the broker, from the workbench token: exactly Bob-41's formula
    (mqtt_auth_protocol.md §2, verified on the wire and accepted live), client id "pcf_" + md5(token). The broker
    decrypts the password and checks the token. 0.29.2-0.30.0 signed md5(token + "/" + printer id) instead, and a
    Kobra 4 Combo report got CONNACK 5 with it: UNVERIFIED that the broker refuses other ids (hass-anycubic_cloud
    connects with md5(email + "pcf")), but this is the one seen accepted. One session per account (cloudlink.py) needs
    one id; the token is this app's own (its own loginWithAccessToken), so the id is not Anycubic Slicer Next's."""
    digest = hashlib.md5(token.encode()).hexdigest()
    password = base64.b64encode(encrypt(token.encode())).decode("ascii")
    client_id = "pcf_" + digest
    check = hashlib.md5((client_id + password + client_id).encode()).hexdigest()
    return client_id, "user|pcf|%s|%s" % (email, check), password


def tls_context():
    """TLS to the broker, verified against Anycubic's root CA and the broker's name. SECLEVEL=0: the broker's
    certificate is SHA-1 signed, which OpenSSL leaves out of the handshake at its default level (Bob-41)."""
    ctx = ssl.create_default_context(cadata=CA_PEM)
    try:
        ctx.set_ciphers("DEFAULT@SECLEVEL=0")
    except ssl.SSLError:
        pass
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def https_tls_context():
    """TLS to the API and S3 hosts: the system's roots (SSL_CERT_FILE and a company's own CA included) plus
    HTTPS_CA_PEM. The broker keeps its own context (tls_context)."""
    ctx = ssl.create_default_context()
    if sys.platform.startswith("linux") and not ctx.cert_store_stats().get("x509_ca", 0):
        for path in LINUX_CA_FILES:
            if os.path.isfile(path):
                try:
                    ctx.load_verify_locations(cafile=path)
                    break
                except OSError:   # unreadable or not a bundle (ssl.SSLError is an OSError): try the next one
                    continue
    ctx.load_verify_locations(cadata=HTTPS_CA_PEM)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname, ctx.verify_mode = True, ssl.CERT_REQUIRED
    return ctx


# token store -------------------------------------------------------------------------------------------------------
class TokenStore:
    """cloud.json in the plugin's storage folder, readable by the user only: {"access_token" (the Anycubic account
    sign-in, about a year), "token" (the workbench token made from it), "email", "pc_id"}."""

    def __init__(self, path):
        self.path = os.fspath(path)

    def stamp(self):
        """The plugin replaces the entire file on every sign-in and renewal."""
        try:
            st = os.stat(self.path)
            return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return {k: data[k] for k in ("access_token", "token", "email", "pc_id") if isinstance(data.get(k), str)} \
            if isinstance(data, dict) else {}

    def save(self, data):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, 0o700, exist_ok=True)
        certs._write_private(self.path, json.dumps(data))   # a fresh 0600 file moved into place, no chmod (certs.py)

    def clear(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass


# HTTP ----------------------------------------------------------------------------------------------------------------
def https(method, host, path, headers, body=None, timeout=30, size=None, progress=None, cancelled=None, limit=MAX_BODY):
    """One HTTPS request through http.client (audited by host, like the printer's); body: bytes, or a readable file
    streamed in 64 KiB pieces when size is given. -> (status, body bytes, at most `limit`: no more is read)."""
    try:
        context = https_tls_context()
    except OSError as e:   # a certificate in the system store that OpenSSL can't read; not OrcaSlicer's "denied"
        raise CloudError(tr("Anycubic Cloud not reachable (%s)") % e, code="unreachable") from None
    conn = http.client.HTTPSConnection(host, 443, timeout=timeout, context=context)
    try:
        if size is None:
            conn.request(method, path, body=body, headers=headers)
        else:
            conn.putrequest(method, path, skip_accept_encoding=True)
            for k, v in {**headers, "Content-Length": str(size)}.items():
                conn.putheader(k, v)
            conn.endheaders()
            sent = 0
            while sent < size:
                if cancelled and cancelled():
                    raise kobra.Cancelled(tr("upload cancelled"))
                chunk = body.read(min(65536, size - sent))
                if not chunk:
                    raise CloudError(tr("the file ended before its size"))
                conn.send(chunk)
                sent += len(chunk)
                if progress:
                    progress(sent, size)
        resp = conn.getresponse()
        return resp.status, resp.read(limit)
    except (OSError, http.client.HTTPException) as e:
        if isinstance(e, PermissionError):
            raise CloudError(tr("OrcaSlicer denied network access to %s (grant it in the plugin's permissions)") % host,
                             code="denied") from None
        raise CloudError(tr("Anycubic Cloud not reachable (%s)") % e, code="unreachable") from None
    finally:
        conn.close()


def _int(v, *, exact=False):
    try:
        number = int(v)
    except (TypeError, ValueError, OverflowError):
        return None
    # IDs and refusal codes may be decimal strings. Never round a different number or accept a boolean.
    return number if not exact or str(number) == str(v) else None


def _positive_int(value):
    number = _int(value, exact=True)
    return number if number is not None and number > 0 else None


def _obj(v):
    """A dict, also from a JSON string (the cloud sends some fields as strings); {} otherwise."""
    if isinstance(v, str) and v[:1] == "{":
        try:
            v = json.loads(v)
        except kobra.JSON_ERRORS:   # deeply nested: RecursionError
            return {}
    return v if isinstance(v, dict) else {}


class Account:
    """The signed-in Anycubic account. Thread-safe; tokens never leave this object except to Anycubic."""

    def __init__(self, path, log=print, http=https, sleep=time.sleep, clock=time.monotonic):
        self.store, self.log, self.http, self.sleep, self.clock = TokenStore(path), log, http, sleep, clock
        self._renewals = ()   # clock() of each automatic renewal tried in the last RENEW_WINDOW
        self._lock, self._order = threading.Lock(), threading.Lock()
        self._renewing = threading.Lock()   # one renewal at a time: the threads hit by the same rotation share it
        self._gen = 0   # a sign-in or sign-out: a renewal begun before it changes nothing
        self._stamp = self.store.stamp()
        self._data = self.store.load()
        self._identity = uuid.uuid4()   # shared by a sign-in's workbench renewals, never the next account
        self._expired = False
        # the token a broker refusal renewed to (CloudConnection._refused): refused as well, renewing again won't help
        self.broker_renewed = None
        self._missed = {}   # printer id -> clock() before which its printing job is not looked for again (active_project)
        self.links = {}   # (broker host, port) -> cloudlink.AccountLink: the account's one MQTT session (cloudlink.shared)
        self.login_state = uuid.uuid4().hex   # the browser sign-in's state: only its address is taken
        self._options = None   # (identity, clock() it expires, print_options() answer): never an error

    def _refresh_locked(self, force=False):
        """Another OrcaSlicer window may have renewed, signed in or signed out. No network I/O under this lock."""
        stamp = self.store.stamp()
        if not force and stamp == self._stamp:
            return
        data = self.store.load()
        self._stamp = stamp
        if data != self._data:
            if data.get("access_token") != self._data.get("access_token"):
                self._renewals = ()
                self._identity = uuid.uuid4()
            self._gen += 1
            self._data = data
            self._missed.clear()
            self._expired = False
            self.broker_renewed = None

    def _snapshot(self):
        with self._lock:
            self._refresh_locked()
            return self._data

    @property
    def identity(self):
        """Opaque, local ownership of cloud file IDs. No credentials are given to printer objects."""
        with self._lock:
            self._refresh_locked()
            return self._identity

    def _session(self, original):
        """A new workbench token can continue the operation. A different sign-in must never inherit it."""
        with self._lock:
            self._refresh_locked()
            if not self._data.get("token") or original is not self._identity:
                raise CloudError(tr(NOT_SIGNED_IN), code="signed_out")
            return self._data

    def _set_expired(self, token, expired):
        with self._lock:
            self._refresh_locked()
            if token and token == self._data.get("token"):
                self._expired = expired

    # sign-in
    @property
    def signed_in(self):
        return bool(self._snapshot().get("token"))

    @property
    def expired(self):
        """The session was refused and the stored sign-in could not make a new one: sign in again."""
        with self._lock:
            self._refresh_locked()
            return self._expired

    @property
    def email(self):
        return self._snapshot().get("email", "")

    @property
    def expires(self):
        """When the stored account sign-in ends (its exp, epoch s), 0 when unknown. Nothing can refresh it (the
        refresh needs Casdoor's client secret, which only Anycubic's workbench has): the user signs in again."""
        try:
            exp = int(jwt_claims(self._snapshot().get("access_token", "")).get("exp"))
        except (TypeError, ValueError, OverflowError):
            return 0
        return exp if 0 < exp < 1 << 40 else 0

    def login_url(self):
        """Anycubic's sign-in page for the browser (AUTH_HOST); it ends on LOGIN_REDIRECT with a code."""
        return "https://%s%s?%s" % (AUTH_HOST, AUTH_PATH, urllib.parse.urlencode(
            {"client_id": CLIENT_ID, "response_type": "code", "redirect_uri": LOGIN_REDIRECT, "scope": "read",
             "state": self.login_state}))

    def sign_in(self, text):
        """Sign in with what the user pasted: the address the browser sign-in ended on (its code is exchanged for the
        account sign-in, GET /v3/public/getoauthToken), or an account sign-in itself (RS256 JWT, also from Slicer
        Next's logs). That one is exchanged for a workbench token (POST /v3/public/loginWithAccessToken) and both are
        kept. -> the account's e-mail address. The user's sign-in: automatic renewals start over."""
        with self._lock:
            self._refresh_locked()
            self._gen += 1
            gen = self._gen
        email = self._exchange(extract_token(text) or self._from_code(text), gen)
        with self._lock:
            if gen == self._gen:
                self._renewals = ()
        self.login_state = uuid.uuid4().hex   # that address is used up
        return email

    def _from_code(self, text):
        """The account sign-in for the code in the pasted address. Nothing is sent for an address without a code or
        with another sign-in's state; the code and the refresh token are never kept or logged."""
        text = str(text or "").strip()
        if "://" in text:
            try:
                parts = urllib.parse.urlsplit(text)
            except ValueError:
                raise CloudError(tr(NO_CODE)) from None
            if parts.scheme != "https" or parts.netloc != "login" or parts.path not in ("", "/"):
                raise CloudError(tr(NO_CODE))
        if len(OAUTH_CODE.findall(text)) > 1 or len(OAUTH_STATE.findall(text)) > 1:
            raise CloudError(tr(NO_CODE))
        code, state = OAUTH_CODE.search(text), OAUTH_STATE.search(text)
        if code:
            code = code.group(1)
        elif BARE_CODE.fullmatch(text):
            code = text
        else:
            raise CloudError(tr(NO_CODE))
        # an address from another sign-in page is refused (login CSRF); the bare code has no state to compare
        if state and state.group(1) != self.login_state:
            raise CloudError(tr(OTHER_SIGN_IN))
        try:
            answer = self.call("GET", "/v3/public/getoauthToken?code=" + code, signed_in=False)
        except CloudError as e:
            if getattr(e, "code", None) in ("unreachable", "denied", None):   # not Anycubic's answer about the code
                raise
            raise CloudError(tr(CODE_REFUSED) % (_obj(getattr(e, "answer", None)).get("msg") or e.code),
                             code=e.code) from None
        data = _obj(answer.get("data"))
        token = next((t for t in (data.get("access_token"), data.get("id_token")) if isinstance(t, str) and JWT.fullmatch(t)), "")
        if not token:
            raise CloudError(tr("Anycubic accepted the sign-in but returned no account token"))
        return token

    def _exchange(self, access_token, gen):
        token = extract_token(access_token)
        if not token:
            raise CloudError(tr("that is not an Anycubic sign-in token (it starts with eyJ and has two dots)"))
        with self._lock:
            self._refresh_locked()
            if gen != self._gen:
                raise CloudError(tr(NOT_SIGNED_IN), code="signed_out")
            pc_id = self._data.get("pc_id") or uuid.uuid4().hex.upper()
        answer = self.call("POST", "/v3/public/loginWithAccessToken",
                           {"device_type": DEVICE_TYPE, "access_token": token, "pc_id": pc_id}, signed_in=False)
        data = _obj(answer.get("data"))
        if not isinstance(data.get("token"), str) or not data["token"]:
            raise CloudError(tr("Anycubic Cloud accepted the sign-in but returned no session"))
        email = _obj(data.get("user")).get("user_email") or jwt_claims(token).get("email") or ""
        with self._lock, filelock.locked(self.store.path):
            self._refresh_locked(force=True)
            if gen != self._gen:   # signed out or in again while this was on its way: that wins
                raise CloudError(tr(NOT_SIGNED_IN), code="signed_out")
            saved = {"access_token": token, "token": data["token"], "email": str(email), "pc_id": pc_id}
            self.store.save(saved)
            if token != self._data.get("access_token"):
                self._identity = uuid.uuid4()
            self._data, self._stamp = saved, self.store.stamp()
            self._missed.clear()
            self._expired = False
            links = list(self.links.values())
        for link in links:   # a new session: its login is tried at once
            link.reset()
        return self.email

    def sign_out(self):
        with self._lock, filelock.locked(self.store.path):
            owner = self._identity
            self._refresh_locked(force=True)
            if self._data and self._identity is not owner:
                raise CloudError(tr(NOT_SIGNED_IN), code="signed_out")
            self.store.clear()
            self._gen += 1
            self._data, self._stamp = {}, None
            self._identity = uuid.uuid4()
            self._missed.clear()
            self._renewals = ()
            self.broker_renewed = None
            self._expired = False
            self._options = None

    def renew(self):
        """The broker refused the workbench token (a later sign-in elsewhere rotates it): make a new one from the
        stored sign-in. False when there is none or it is refused too."""
        with self._lock:
            self._refresh_locked()
            access, gen = self._data.get("access_token"), self._gen
        if not access:
            return False
        now = self.clock()
        with self._lock:
            recent = tuple(t for t in self._renewals if now - t < RENEW_WINDOW)
            self._renewals = recent if len(recent) >= RENEW_LIMIT else recent + (now,)
        if len(recent) >= RENEW_LIMIT:
            if not self._expired:   # once, not on every poll after
                self.log("kobracontrol: Anycubic Cloud session renewed %d times within %d min: another Anycubic app keeps "
                         "signing in to this account; not renewing again" % (len(recent), RENEW_WINDOW // 60))
            return False
        try:
            self._exchange(access, gen)
            return True
        except kobra.KobraError as e:
            # rotated nothing of this sign-in; a sign-in meanwhile ("signed_out", another gen) started its own count
            if getattr(e, "code", None) in ("unreachable", "denied"):
                with self._lock:
                    if gen == self._gen:
                        self._renewals = recent
                raise   # a failed network request must never turn into a demand for another sign-in
            self.log("kobracontrol: Anycubic Cloud sign-in not renewed (%s)" % e)
            return False

    # API
    def call(self, method, path, body=None, signed_in=True, timeout=30, *, owner=None, before_send=None):
        """A signed API call -> its JSON answer; CloudError unless code is 1. A session the cloud refused as rotated
        (INVALID_TOKEN: the account signed in elsewhere) is renewed from the stored sign-in once, and the call made
        again; when that fails too, `expired` is set and the error raised. before_send(attempt) checks the operation
        before each signed attempt, including after a renewal. A failed check is never a refusal of the order."""
        original = self.identity if signed_in and owner is None else owner
        for attempt in range(2):
            session = self._session(original) if signed_in else {}
            if before_send is not None:
                before_send(attempt)
                session = self._session(original)   # the checks themselves can renew or observe another sign-in
            try:
                answer = self._call(method, path, body, session.get("token", ""), timeout)
            except CloudError as e:
                if not signed_in or getattr(e, "code", None) != INVALID_TOKEN:
                    raise
                self._session(original)
                if not attempt and self._renew_after(session["token"]):
                    continue
                self._session(original)
                self._set_expired(session["token"], True)
                ended = 0 < self.expires < time.time()
                raise CloudError(tr(SIGN_IN_ENDED if ended else SESSION_ENDED), code=INVALID_TOKEN) from None
            if signed_in:
                self._session(original)
            return answer

    def _renew_after(self, refused):
        """Renew the session the cloud refused, unless another thread already did. -> whether a newer one exists."""
        with self._renewing:
            current = self._snapshot()
            if not current.get("token"):
                return False
            if current["token"] != refused:
                return True
            gen = self._gen
            if self.renew():
                return True
            with self._lock:
                if gen != self._gen:   # a sign-in or sign-out came meanwhile: its session (if any) is the one to use
                    return bool(self._data.get("token"))
                self._expired = True
            return False

    def _call(self, method, path, body, token, timeout):
        payload = None if body is None else json.dumps(body, separators=(",", ":")).encode()
        status, raw = self.http(method, API_HOST, API_ROOT + path, signed_headers(token), payload, timeout)
        try:
            answer = json.loads(raw)
        except kobra.JSON_ERRORS:   # deeply nested: RecursionError
            answer = None
        if not isinstance(answer, dict):
            raise CloudError(tr("Anycubic Cloud answered HTTP %d without JSON") % status, code="unreachable")
        if status in (408, 429) or status >= 500:
            raise CloudError(tr("Anycubic Cloud not reachable (%s)") % ("HTTP %d" % status), code="unreachable")
        if type(answer.get("code")) is not int or answer["code"] != 1:
            # A refusal can echo the query or login body. Neither that payload nor our token belongs in an error.
            message = str(answer.get("msg") or "")
            auth_code = OAUTH_CODE.search(path)
            for secret in (token, _obj(body).get("access_token"), auth_code.group(1) if auth_code else ""):
                if secret:
                    message = message.replace(secret, "[hidden]")
            message = diagnostics.mask(message)[:500]
            code = _int(answer.get("code"), exact=True)
            error = CloudError(tr("Anycubic Cloud refused it (code %s): %s") % (code, message), code=code)
            error.answer = {"code": code, "msg": message}
            error.order_refused = path == SEND_ORDER and code not in (None, 1, INVALID_TOKEN)
            raise error
        return answer

    def print_options(self):
        """{str(machine_type): frozenset of CLOUD_PRINT_OPTIONS names} from GET PRINT_OPTIONS_PATH, kept for
        PRINT_OPTIONS_TTL per sign-in (a sign-in, sign-out or another account asks again). Malformed entries are
        skipped; a failure raises and is not kept."""
        owner = self.identity
        kept = self._options
        if kept is not None and kept[0] is owner and self.clock() < kept[1]:
            return kept[2]
        answer = self.call("GET", PRINT_OPTIONS_PATH, owner=owner)
        found = {}
        for entry in answer.get("data") if isinstance(answer.get("data"), list) else ():
            if not isinstance(entry, dict):
                continue
            model = _int(entry.get("machine_type"))
            if model is None:
                continue
            options = entry.get("option") if isinstance(entry.get("option"), list) else ()
            found[str(model)] = frozenset(o.get("name") for o in options
                                          if isinstance(o, dict) and isinstance(o.get("name"), str)
                                          and o.get("name") in CLOUD_PRINT_OPTIONS)
        with self._lock:
            if owner is self._identity:
                self._options = (owner, self.clock() + PRINT_OPTIONS_TTL, found)
        return found

    def printers(self):
        """The account's FDM printers: [{"id", "key", "name", "machine_type", "device_status", "is_printing", ...}]."""
        body = {"page": 1, "limit": 1000, "is_farm": 0, "query_status": 0, "printer_id": 0, "machine_type": 0,
                "bulk_id": 0, "query_project": 0, "sort_by": 0, "type": "FDM", "label_name": None, "printer_ids": [],
                "ams_info": {"use_ams": False, "padding2": 0, "padding1": 0, "padding": 0, "ams_box_mapping": []}}
        data = self.call("POST", "/work/printer/getPrinters", body).get("data")
        return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []

    def printer(self, pid):
        return next((p for p in self.printers() if str(p.get("id")) == str(pid)), None)

    def printer_info(self, pid):
        """The printer's details (GET /v2/printer/info): its ACE units under `multi_color_box` (one object or a list),
        `head_tools_model`, firmware (hass-anycubic_cloud's printer_info endpoint; S1 fixture there)."""
        return _obj(self.call("GET", "/v2/printer/info?id=%d" % int(pid)).get("data"))

    def printer_home(self, pid):
        """The printer as Anycubic Slicer Next's Workbench reads it (GET /v5/printer/home): the spool holder and every
        ACE under `material_shelves` (multi_color_box, head_tools_model), and has_multi_color_box."""
        return _obj(_obj(self.call("GET", "/v5/printer/home?printer_id=%d" % int(pid)).get("data")).get("printer"))

    def active_projects(self):
        """{printer id: its newest job that has not ended}, every printer of the account from one call. The account's
        newest PROJECTS jobs: a long print stays found while the other printers finish many short ones."""
        data = self.call("GET", "/work/project/getProjects?page=1&limit=%d" % PROJECTS).get("data")
        out = {}
        for p in data if isinstance(data, list) else []:
            if isinstance(p, dict) and _int(p.get("print_status")) in ACTIVE:
                out.setdefault(str(p.get("printer_id")), p)
        return out

    def active_project(self, pid, entry=None):
        """The newest job on this printer that has not ended, None when there is none. A printer whose list entry says
        it is busy while its job is not among the account's newest PROJECTS (many newer jobs on other printers) is
        looked up among the jobs that are printing (getProjects print_status=1, hass-anycubic_cloud list_all_projects)."""
        project = self.active_projects().get(str(pid))
        if project is None and busy(entry) and self.clock() >= self._missed.get(str(pid), 0.0):
            try:
                data = self.call("GET", "/work/project/getProjects?page=1&limit=%d&print_status=%d" % (PROJECTS, PRINTING)).get("data")
            except kobra.KobraError as e:   # the status already read stays; busy() keeps prints refused
                self.log("kobracontrol: Anycubic Cloud printing jobs not read (%s)" % e)
                data = None
            project = next((p for p in data if isinstance(p, dict) and str(p.get("printer_id")) == str(pid)), None) \
                if isinstance(data, list) else None
            if project is None:   # a print from the printer's own files has no account job: not asked on every poll
                self._missed[str(pid)] = self.clock() + MISS_AGAIN
        return project

    def upload(self, name, source, size, progress=None, cancelled=None, keep=False, *, owner=None):
        """The G-code into the account's cloud storage, unchanged -> its file id. Lock, PUT to the presigned URL,
        claim, then always unlock (deleting the stored object when nothing was claimed). A file printed right away is
        temporary: it does not fill the user's cloud storage (OrcaCubic's is_temp_file). keep: stored to print later
        (Send, Upload only), so it is a normal file that the storage list (Files) shows."""
        def check(_attempt=0):
            if cancelled and cancelled():
                raise kobra.Cancelled(tr("upload cancelled"))

        owner = self.identity if owner is None else owner
        lock = _obj(self.call("POST", "/v2/cloud_storage/lockStorageSpace",
                              {"size": int(size), "name": name, "is_temp_file": 0 if keep else 1},
                              owner=owner, before_send=check).get("data"))
        if not lock.get("id"):
            raise CloudError(tr("Anycubic Cloud gave no upload address"))
        file_id = None
        try:
            url = lock.get("preSignUrl") or lock.get("url")
            if not isinstance(url, str) or not url.startswith("https://"):
                raise CloudError(tr("Anycubic Cloud gave no upload address"))
            try:
                parts = urllib.parse.urlsplit(url)
                port = parts.port
            except ValueError:
                raise CloudError(tr("Anycubic Cloud gave no upload address")) from None
            if parts.hostname not in UPLOAD_HOSTS or port not in (None, 443):   # only Anycubic's storage takes the G-code
                raise CloudError(tr("Anycubic Cloud gave no upload address"))
            self._session(owner)
            check()
            opened = open(source, "rb") if isinstance(source, str) else None
            try:
                status, raw = self.http("PUT", parts.hostname, parts.path + ("?" + parts.query if parts.query else ""),
                                        {"Content-Type": "application/octet-stream"}, opened or source, 600, size,
                                        progress, cancelled)
            finally:
                if opened:
                    opened.close()
            if status not in (200, 201):
                raise CloudError(tr("the cloud storage refused the upload (HTTP %d)") % status)
            claim = self.call("POST", "/v2/profile/newUploadFile", {"user_lock_space_id": lock["id"]},
                              owner=owner, before_send=check)
            file_id = _positive_int(_obj(claim.get("data")).get("id"))
            if not file_id:
                raise CloudError(tr("Anycubic Cloud returned no file id for the upload"))
        finally:
            try:
                self.call("POST", "/v2/cloud_storage/unlockStorageSpace",
                          {"id": lock["id"], "is_delete_cos": 0 if file_id else 1}, owner=owner)
            except kobra.KobraError as e:
                self.log("kobracontrol: Anycubic Cloud storage not unlocked (%s)" % e)
        return file_id

    def _fresh(self, pid):
        """The printer as the cloud sees it now; CloudError when it is gone or offline."""
        entry = self.printer(pid)
        if entry is None:
            raise CloudError(tr(NOT_ON_ACCOUNT) % pid, code="gone")
        if _int(entry.get("device_status")) != 1:
            raise CloudError(tr(OFFLINE) % (entry.get("name") or pid), code="offline")
        return entry

    def _file_rows(self, owner):
        # Read every raw page before returning a usable list. Renamed files, paging churn or a server
        # ignoring "page" must not let a partial result authorize a deletion or a native name-only print.
        deadline = self.clock() + 30
        seen = set()
        for page in range(1, CLOUD_FILE_PAGES + 2):
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise CloudError(tr(INCOMPLETE_FILES))
            data = self.call("POST", "/work/index/files", {"page": page, "limit": CLOUD_FILES},
                             owner=owner, timeout=remaining).get("data")
            if not isinstance(data, list) or len(data) > CLOUD_FILES or (page > CLOUD_FILE_PAGES and data):
                raise CloudError(tr(INCOMPLETE_FILES))
            ids = {_positive_int(f.get("id")) for f in data if isinstance(f, dict)}
            ids.discard(None)
            if seen.intersection(ids):
                raise CloudError(tr(INCOMPLETE_FILES))
            seen.update(ids)
            yield from data
            if len(data) < CLOUD_FILES:
                return

    def files(self, *, owner=None):
        """The account's G-code files in Anycubic Cloud storage (POST /work/index/files, hass-anycubic_cloud's
        get_user_cloud_files), newest first: [{"id", "filename", "size", "timestamp"}]."""
        out = []
        for f in self._file_rows(self.identity if owner is None else owner):
            name = f.get("old_filename") or f.get("filename") if isinstance(f, dict) else None
            if not isinstance(name, str):
                raise CloudError(tr(FILE_CHANGED))
            if name.lower().endswith(".gcode"):
                fid = _positive_int(f.get("id"))
                if not fid:
                    raise CloudError(tr(FILE_CHANGED))
                out.append({"id": fid, "filename": name, "size": _int(f.get("size")) or 0,
                            "timestamp": _int(f.get("time")) or _int(f.get("create_time")) or 0})
        return sorted(out, key=lambda f: -f["timestamp"])

    def delete_files(self, ids, *, owner=None, before_send=None):
        """Delete files from the account's cloud storage (POST /work/index/delFiles)."""
        return self.call("POST", "/work/index/delFiles", {"idArr": [int(i) for i in ids]},
                         owner=owner, before_send=before_send)

    def _dispatch(self, owner, pid, order_id, data, check_job, *, name_job=False, ams_info=None, guard=None):
        """With the order lock held, repeat the operation's checks even on a refused token. A retry belongs
        to the original job (or idle printer), including orders whose wire format always uses project_id 0."""
        body = {"order_id": order_id, "printer_id": int(pid), "project_id": 0,
                "data": data, "ams_info": ams_info, "settings": None}
        job = None

        def prepare(attempt):
            nonlocal job
            # Even a status read may renew. Never combine an old idle reading with a new session's job list.
            for reread in range(2):
                if guard:
                    guard()
                token = self._session(owner)["token"]
                current = check_job(self._fresh(pid))
                if (attempt or reread) and current != job:
                    raise CloudError(tr(kobra.JOB_CHANGED))
                job = current
                if self._session(owner)["token"] == token:
                    break
            else:
                raise CloudError(tr(kobra.JOB_CHANGED))
            if name_job:
                body["project_id"] = job
            if guard:
                guard()   # cancellation or a new selection during the status requests

        return self.call("POST", SEND_ORDER, body, owner=owner, before_send=prepare)

    def start_print(self, pid, file_id, ams=None, data=None, task=None, *, owner=None, guard=None, supported=None):
        """Order 1 for an uploaded file, after a fresh look: the printer is online and runs no job (one that started
        while the file uploaded is never interrupted). Only "No file found" is retried. ams: the print/start
        ams_settings ({"use_ams", "ams_box_mapping"}): the cloud order takes the same entries as `ams_info`
        (hass-anycubic_cloud AnycubicProjectCtrlOrderRequest); none for a printer without an ACE. data: the order's
        data instead of the cloud file's (a file on the printer: local_print_data). task: the print window's options as
        the LAN print/start's task_settings (kobra.print_file_payload); supported: the printer's cloud print options
        (print_options()): see task_settings()."""
        def require_idle(entry):
            if busy(entry) or self.active_project(pid, entry) is not None:
                raise CloudError(tr(IS_BUSY) % (entry.get("name") or pid))

        owner = self.identity if owner is None else owner
        with self._order:
            mapping = list((ams or {}).get("ams_box_mapping") or [])
            ams_info = {"use_ams": True, "ams_box_mapping": mapping} if mapping and (ams or {}).get("use_ams") else None
            if data is None:
                data = {"filetype": 0, "file_key": "", "file_name": "", "file_id": int(file_id), "hollow_param": None,
                        "task_settings": task_settings(task, supported), "is_delete_file": 0, "matrix": "",
                        "project_type": 1, "punching_param": None, "slice_param": None, "slice_size": None,
                        "template_id": 0}
            attempt = 0
            while True:
                # A refused order can be retried only while the selected printer is still idle.
                try:
                    return self._dispatch(owner, pid, ORDERS["print"], data, require_idle, ams_info=ams_info, guard=guard)
                except CloudError as e:
                    if not getattr(e, "order_refused", False):
                        raise
                    sent = _obj(data.get("task_settings"))
                    extra = sorted(set(sent) - VERIFIED_TASK)
                    # only an answer that refused the order (never a timeout: the order may have gone through) sends
                    # it again, as the verified order without the unverified options (task_settings())
                    if extra and "No file found" not in e.answer["msg"]:
                        self.log("kobracontrol: Anycubic Cloud refused the print with %s (%s); sending it without them"
                                 % (", ".join(extra), e))
                        data = {**data, "task_settings": {k: sent[k] for k in VERIFIED_TASK}}
                        continue
                    attempt += 1
                    if "No file found" not in e.answer["msg"] or attempt == NO_FILE_TRIES:
                        raise
                self.sleep(NO_FILE_WAIT)

    def control(self, pid, action, taskid=None, *, owner=None):
        """Pause, resume or stop (orders 2, 3, 4) the printer's active job, re-read right before sending: a job that
        already ended, or one in the other state, is never ordered about. One order at a time."""
        def require_job(entry):
            name = entry.get("name") or pid
            project = self.active_project(pid, entry)
            job = _positive_int(project.get("id")) if project else None
            if not job:
                raise CloudError(tr(NO_JOB) % name)
            if taskid is not None and str(project["id"]) != str(taskid):
                raise CloudError(tr(kobra.JOB_CHANGED))
            paused = _int(project.get("pause")) not in (None, 0)
            printing = _int(project.get("print_status")) == PRINTING
            if action == "pause" and (paused or not printing) or action == "resume" and not (paused and printing):
                raise CloudError(tr("%s is not possible now: the job on %s is %s; nothing was sent")
                                 % (tr(VERB[action]), name, tr("paused") if paused else tr("printing")))
            return job

        owner = self.identity if owner is None else owner
        with self._order:
            return self._dispatch(owner, pid, ORDERS[action], None, require_job, name_job=True)

    def order(self, pid, order_id, data, during_job=False, idle=False, *, owner=None, guard=None):
        """An order without a job (the ACE's), after a fresh look: the printer is on the account and online and, unless
        during_job (drying), runs no job or a paused one (the view can be REST_EVERY seconds old); idle: no job at
        all, paused included (a file delete must not take the paused job's file). One order at a time; project_id 0
        as hass-anycubic_cloud sends these. -> True."""
        def check_job(entry):
            if during_job:   # read-only list operations and stopping a dryer
                return
            project = self.active_project(pid, entry)
            if project is None and not busy(entry):
                return
            job = _positive_int(project.get("id")) if project else None
            if idle or not job or _int(project.get("print_status")) != PRINTING or not _positive_int(project.get("pause")):
                raise CloudError(tr(IS_BUSY) % (entry.get("name") or pid))
            return job

        owner = self.identity if owner is None else owner
        with self._order:
            self._dispatch(owner, pid, order_id, data, check_job, guard=guard)
        return True

    def job_order(self, pid, order_id, data, need_job=True, *, owner=None):
        """An order that names the printer's job, re-read right before (the view can be REST_EVERY seconds old):
        print settings (order 6, hass-anycubic_cloud _send_order_change_print_settings) need a running or paused one;
        the light (1233) names it when there is one, else project 0 (hass sends the printer's latest project). One
        order at a time. -> True."""
        def check_job(entry):
            project = self.active_project(pid, entry)
            job = _positive_int(project.get("id")) if project else None
            if (need_job or project is not None) and job is None:
                raise CloudError(tr(ONLY_PRINTING))
            return job or 0

        owner = self.identity if owner is None else owner
        with self._order:
            self._dispatch(owner, pid, order_id, data, check_job, name_job=True)
        return True

    def mqtt_login(self):
        """(client id, username, password) of the account's MQTT session (cloudlink.AccountLink), from the current
        workbench token: a renewed token logs in with its own."""
        session = self._snapshot()
        token = session.get("token")
        if not token:
            raise CloudError(tr(NOT_SIGNED_IN), code="signed_out")
        if not session.get("email"):   # the broker's username needs it
            raise CloudError(tr(NO_EMAIL), code="signed_out")
        return mqtt_login(token, session["email"])

    def mqtt_credentials(self, entry):
        """(kobra.Credentials for the broker, MQTT client id) of one printer entry: the account session's login."""
        client_id, username, password = self.mqtt_login()
        return kobra.Credentials(MQTT_HOST, username, password, str(entry.get("key") or ""),
                                 str(entry.get("machine_type") or ""), str(entry.get("name") or "")), client_id


def _without_unknown_amounts(box):
    """The box with each slot's consumables_percent and weight left out when the cloud gives 0 or nothing: it reports no
    remaining filament for ACE slots, and 0 would read as an empty spool."""
    slots = box.get("slots")
    if not isinstance(slots, list):
        return box
    return {**box, "slots": [{k: v for k, v in sl.items() if k not in ("consumables_percent", "weight") or v}
                             if isinstance(sl, dict) else sl for sl in slots]}


def _clean_box(box):
    """The box with a numeric id ("-1" is the spool holder: ace._is_head compares numbers) and no unknown amounts."""
    number = _int(box.get("id"))
    return _without_unknown_amounts(box if number is None else {**box, "id": number})


def _normalise_boxes(boxes):
    """One box or a list of them -> the boxes with an id, cleaned; [] for anything else."""
    boxes = [boxes] if isinstance(boxes, dict) else boxes if isinstance(boxes, list) else []
    return [_clean_box(b) for b in boxes if isinstance(b, dict) and _int(b.get("id")) is not None]


def _box_fields(info):
    """What a printer details answer says about its boxes, for Save diagnostics (diagnostics.RawReports)."""
    out = {k: info[k] for k in ("multi_color_box", "head_tools_model", "has_multi_color_box") if k in info}
    shelves = _obj(info.get("material_shelves"))   # decoded: diagnostics.mask reads plain JSON
    return {**out, "material_shelves": shelves} if shelves else out


def busy(entry):
    """The printers list says this printer runs a job (is_printing BUSY), whether or not its job was found."""
    return isinstance(entry, dict) and _int(entry.get("is_printing")) == BUSY


VERIFIED_TASK = {"ai_detect", "camera_timelapse"}   # order 1 task_settings seen accepted live (Bob-41)
TASK_OPTIONS = ("auto_leveling", "vibration_compensation", "flow_calibration")


def cloud_option_features(supported):
    """The info/report features a cloud printer has from its print options (Account.print_options): every one
    explicit, True only for an option the cloud lists for its model."""
    supported = supported or ()
    return {feature: option in supported for option, feature in CLOUD_PRINT_OPTIONS.items()}


def task_settings(lan=None, supported=None):
    """Order 1's task_settings from the LAN print/start's (kobra.print_file_payload), so a cloud print carries the
    print window's options. ai_detect and camera_timelapse are the cloud's own names (Bob-41's live order,
    hass-anycubic_cloud AnycubicBaseStartPrintRequest); timelapse maps onto camera_timelapse. supported: the options
    the cloud lists for the printer's model (Account.print_options). Anycubic Slicer Next 2.0.0.7
    (RemoteManger::SendRemotePrint) sends auto_leveling, vibration_compensation and flow_calibration as 0/1 for each
    one listed, so they go the same way, and not at all when not listed. Without `supported` an option goes only when
    on, so a print without any is the verified order byte for byte. Drying (dry_mode, drying_settings) never goes: it
    stays behind DRYING_ENABLED, and Slicer Next does not send it either."""
    lan = lan if isinstance(lan, dict) else {}
    timelapse = lan.get("timelapse")
    timelapse = isinstance(timelapse, dict) and timelapse.get("status") \
        and (supported is None or "camera_timelapse" in supported)
    out = {"ai_detect": 0, "camera_timelapse": 1 if timelapse else 0}
    for key in TASK_OPTIONS:
        if supported is None:
            if lan.get(key):
                out[key] = 1
        elif key in supported:
            out[key] = 1 if lan.get(key) else 0
    return out


def local_print_data(filename, filetype, task=None, supported=None):
    """Order 1's data for a file already on the printer (filetype 1) or its USB stick (2): hass-anycubic_cloud
    data_models/orders.py AnycubicStartPrintRequestLocal / Udisk, the file in the root folder."""
    return {"filetype": filetype, "file_key": "", "file_name": "", "task_settings": task_settings(task, supported),
            "filename": filename, "filepath": "/"}


def box_report(info):
    """The boxes in a /v5/printer/home (material_shelves) or /v2/printer/info answer as the multiColorBox/report
    kobra.State folds, None without any. An ACE 2 Pro is an ordinary unit there with model_id 40002 (an ACE Pro is
    40001)."""
    shelves = _obj(info.get("material_shelves"))
    boxes = _normalise_boxes(shelves.get("multi_color_box")) or _normalise_boxes(info.get("multi_color_box"))
    if not boxes:
        return None
    data = {"multi_color_box": boxes}
    source = next((d for d in (shelves, info) if d.get("head_tools_model") is not None), info)
    if "head_tools_model" in source:
        data["head_tools_model"] = source["head_tools_model"]
    return {"type": "multiColorBox", "action": "getInfo", "state": "success", "code": 200, "data": data}


def info_report(entry, project):
    """A printers list entry and its active job as the info/report kobra.State already folds. Field names: Bob-41's
    capture of a Kobra 2 Pro (getPrinters `parameter`, `version`; getProjects `progress`, `remain_time`, `pause`);
    remain_time in minutes as on the LAN (live check 2026-12-07: 44 %, print_time 377, remain_time 497)."""
    temps = _obj(entry.get("parameter"))
    data = {"printerName": str(entry.get("name") or ""), "version": str(_obj(entry.get("version")).get("firmware_version") or ""),
            "temp": {k: temps[k] for k in ("curr_nozzle_temp", "curr_hotbed_temp", "target_nozzle_temp", "target_hotbed_temp")
                     if isinstance(temps.get(k), (int, float))},
            "state": "busy" if project or busy(entry) else "free", "project": None}
    if project:
        # print_status 4-7: not ended, not printing yet (Bob-41 ACTIVE): "busy" in a job folds as preparing, so Stop
        # stays and Pause waits for printing (control() refuses it anyway)
        printing = _int(project.get("print_status")) == PRINTING
        data["project"] = {"state": "paused" if _int(project.get("pause")) else "printing" if printing else "busy",
                           "taskid": str(project.get("id") or ""), "progress": _int(project.get("progress")) or 0,
                           "remain_time": _int(project.get("remain_time")) or 0,
                           "filename": str(project.get("gcode_name") or project.get("name") or "")}
        filetype = project.get("filetype")
        if type(filetype) in (int, str):
            data["project"]["filetype"] = filetype
    return {"type": "info", "action": "report", "state": "done", "code": 200, "data": data}


@dataclasses.dataclass(frozen=True)
class CloudFile:
    """Internal reference. A filename lookup is never enough to identify a confirmed cloud print."""
    owner: uuid.UUID = dataclasses.field(repr=False)
    printer_id: str
    name: str
    file_id: int
    size: int
    timestamp: int = 0
    uploaded_at: float | None = None   # only temporary uploads expire locally

    @property
    def revision(self):
        """Opaque to the page and stable across workbench renewals and MQTT reconnects."""
        key = json.dumps([self.printer_id, self.name, self.file_id, self.size, self.timestamp]).encode()
        return hashlib.blake2s(key, key=self.owner.bytes, digest_size=16).hexdigest()


class CloudPrinter:
    """The kobra.Printer surface over the cloud. Status arrives on the account's MQTT session (`inner`, read only:
    nothing is published on it); every command is a REST order. Anything else raises NOT_ON_CLOUD."""

    _files_lock = threading.Lock()   # only the shared maps, never network I/O

    def __init__(self, conn, inner):
        # filename -> cloud file id, kept by the connection: a reconnect makes a new CloudPrinter between an upload and
        # its print. _uploads: the files sent in this session (temporary, not in the storage list), apart from the
        # listed ones, so a listing never swaps an older file of the same name in for the one just sent.
        files, uploads = getattr(conn, "cloud_files", None), getattr(conn, "cloud_uploads", None)
        self.conn, self.inner, self._files = conn, inner, files if isinstance(files, dict) else {}
        self._uploads = uploads if isinstance(uploads, dict) else {}
        self._owner = conn._owner if isinstance(conn, CloudConnection) else conn.account.identity
        self._app_topic = False

    @property
    def _account(self):
        if self._owner is not getattr(self.conn.account, "identity", None):
            raise CloudError(tr(NOT_SIGNED_IN), code="signed_out")
        return self.conn.account

    connected = property(lambda self: self.inner.connected)
    last_rx = property(lambda self: self.inner.last_rx)
    tls_fingerprint = property(lambda self: "")
    creds = property(lambda self: getattr(self.inner, "creds", None))   # its serial keys the spool holder's material

    def connect(self, wait=True):
        return self.inner.connect(wait)

    def close(self):
        self.inner.close()

    def query_info(self):
        self.conn.poll_now()

    def upload(self, filename, source, upload_url, size=None, progress=None, cancelled=None, keep=False):
        file_id = self._account.upload(filename, source, size, progress, cancelled, keep, owner=self._owner)
        ref = CloudFile(self._owner, self.conn.printer_id, filename, file_id, size,
                        uploaded_at=None if keep else time.monotonic())
        with self._files_lock:
            if keep:   # stored: listed in Files under that name, never a pending print's temporary file
                self._uploads.pop(filename, None)
                self._files[filename] = file_id
            else:
                self._uploads[filename] = ref
        return {"state": "done", "code": 200, "cloud_file": ref}

    def uploaded(self, filename, ref=None):
        """Sent to the cloud in this session and not printed yet: what a pending print starts (temporary uploads are
        not in the storage list, so the bridge can't check it there)."""
        with self._files_lock:
            current = self._uploads.get(filename)
            if current is None or (ref is not None and current is not ref):
                return False
            if time.monotonic() - current.uploaded_at > UPLOAD_TTL:
                self._uploads.pop(filename, None)
                return False
            return current.owner is self._owner and current.printer_id == self.conn.printer_id

    # The Files tab over the cloud: the account's cloud storage ("cloud"), the printer's own ("printer") and its USB
    # stick ("usb"). Those two are REST orders whose answer comes on the account's MQTT; nothing is published there.
    places = ("cloud",) + tuple(PLACES)

    def _printer_list(self, place):
        order, action, _, _ = PLACES[place]
        if not self._app_topic:   # once per session; a refusal leaves the public topic, which may carry it too
            self._app_topic = True
            creds = getattr(self.inner, "creds", None)
            if creds is not None:
                self.inner.subscribe(APP_TOPIC % (creds.mode_id, creds.device_id))
        reply = self.inner.expect("file", lambda r: r.get("action") == action, FILE_LIST_WAIT,
                                  lambda: self._account.order(self.conn.printer_id, order, {}, during_job=True,
                                                              owner=self._owner))
        reply = kobra.check_reply(reply, tr("the file list"))
        return kobra._file_records(_obj(reply.get("data")).get("records"))

    def _listed(self, f):
        ref = CloudFile(self._owner, self.conn.printer_id, f["filename"], f["id"], f["size"], f["timestamp"])
        return {"filename": ref.name, "size": f["size"], "timestamp": f["timestamp"], "cloud_file": ref}

    def unique_files(self, names):
        """Resolve a whole selection against one fresh snapshot, refusing duplicate names or shared IDs."""
        files = self._account.files(owner=self._owner)
        counts = Counter(f["id"] for f in files)
        wanted = set(names)
        found = {}
        for f in files:
            name = f["filename"]
            if name in wanted:
                if name in found or counts[f["id"]] != 1:
                    raise CloudError(tr(FILE_CHANGED))
                found[name] = self._listed(f)
        if found.keys() != wanted:
            raise CloudError(tr(FILE_CHANGED))
        return found

    def file_reference(self, name):
        """OrcaSlicer's native file manager supplies only a name. Do not guess between namesakes."""
        return self.unique_files([name])[name]["cloud_file"]

    def list_files(self, timeout=15, place="cloud"):
        if place in PLACES:
            return self._printer_list(place)
        newest = {}
        for f in self._account.files(owner=self._owner):   # the page tells rows apart by name
            newest.setdefault(f["filename"], f)   # only the newest is offered for print; delete requires a unique name
        with self._files_lock:
            self._files.clear()
            self._files.update({name: f["id"] for name, f in newest.items()})
        return [self._listed(f) for f in newest.values()]

    def file_details(self, filename, timeout=8):
        return {}   # no slicing details or thumbnail over the cloud: the print uses the loaded slots in order

    def delete_files(self, filenames, timeout=8, place="cloud", *, cloud_refs=None, guard=None):
        account = self._account
        if place in PLACES:   # one order per file, data as hass-anycubic_cloud _send_order_delete_local_file
            for name in filenames:
                account.order(self.conn.printer_id, PLACES[place][2], {"filename": name, "filetype": -1, "path": "/"},
                              idle=True, owner=self._owner, guard=guard)
            return {"state": "done", "code": 200}
        if (not filenames or not isinstance(cloud_refs, dict) or len(cloud_refs) != len(filenames)
                or cloud_refs.keys() != set(filenames)):
            raise CloudError(tr(FILE_CHANGED))

        def selection():
            found = self.unique_files(filenames)
            refs = {name: found[name]["cloud_file"] for name in filenames}
            if any(ref.revision != cloud_refs[name] for name, ref in refs.items()):
                raise CloudError(tr(FILE_CHANGED))
            return {name: ref.file_id for name, ref in refs.items()}

        ids = selection()

        def check(attempt):
            if attempt and selection() != ids:
                raise CloudError(tr(FILE_CHANGED))
            if guard:
                guard()

        account.delete_files(ids.values(), owner=self._owner, before_send=check)
        with self._files_lock:
            for name, file_id in ids.items():
                if self._files.get(name) == file_id:
                    self._files.pop(name)
        return {"state": "done", "code": 200}

    def start_print(self, payload, timeout=15, place="cloud", *, cloud_file=None, guard=None):
        name, task = payload.get("filename"), payload.get("task_settings")
        if place in PLACES:
            supported = self.conn.cloud_options
            self._account.start_print(self.conn.printer_id, 0, payload.get("ams_settings"),
                                      local_print_data(name, PLACES[place][3], task, supported), task=task,
                                      owner=self._owner, guard=guard, supported=supported)
        else:
            listed = bool(payload.get(kobra.LISTED))

            def check():
                if guard:
                    guard()
                if (not isinstance(cloud_file, CloudFile) or cloud_file.owner is not self._owner
                        or cloud_file.printer_id != self.conn.printer_id or cloud_file.name != name
                        or listed != (cloud_file.uploaded_at is None) or not listed and not self.uploaded(name, cloud_file)):
                    raise CloudError(tr("%s was not uploaded to Anycubic Cloud in this session; nothing was sent") % name)

            check()
            self._account.start_print(self.conn.printer_id, cloud_file.file_id, payload.get("ams_settings"),
                                      task=task, owner=self._owner, guard=check, supported=self.conn.cloud_options)
            if not listed:
                with self._files_lock:
                    if self._uploads.get(name) is cloud_file:
                        self._uploads.pop(name)
        self.conn.poll_now()
        return {"state": "done", "code": 200, "action": "start"}

    def _control(self, action, taskid):
        self._account.control(self.conn.printer_id, action, taskid, owner=self._owner)
        self.conn.poll_now()
        return {"state": "done", "code": 200}

    def pause_print(self, taskid="-1"):
        return self._control("pause", taskid)

    def resume_print(self, taskid="-1"):
        return self._control("resume", taskid)

    def stop_print(self, taskid="-1"):
        return self._control("stop", taskid)

    # The ACE: one order each, with hass-anycubic_cloud's data (_send_order_multi_color_box_*): the LAN's multiColorBox
    # data, except that a retract names no slot and drying sends remain_time null.
    def _order(self, order_id, box, during_job=False, *, idle=False, guard=None):
        self._account.order(self.conn.printer_id, order_id, {"multi_color_box": box}, during_job,
                            idle=idle, owner=self._owner, guard=guard)
        self.conn.poll_now()
        return True

    def set_dry(self, ace_ids, drying):
        if drying.get("status") and not DRYING_ENABLED:   # stopping heats nothing: it always goes
            raise CloudError(tr(DRYING_OFF))
        status = {"duration": int(drying.get("duration") or 0), "remain_time": None, "status": int(drying.get("status") or 0),
                  "target_temp": int(drying.get("target_temp") or 40)}
        return self._order(DRY_ORDER, [{"id": i, "drying_status": dict(status)} for i in ace_ids], during_job=True)

    def feed_filament(self, box_id, local_slot, type_):
        slot = -1 if type_ == RETRACT else local_slot
        return self._order(FEED_ORDER, [{"id": box_id, "feed_status": {"slot_index": slot, "type": type_}}])

    def set_ams_slot_info(self, box_id, local_slot, type_, color):
        return self._order(SLOT_ORDER, [{"id": box_id, "slots": [{"index": local_slot, "type": type_, "color": list(color)}]}])

    def set_auto_feed(self, ace_id, on, *, idle=False, guard=None):
        return self._order(AUTO_FEED_ORDER, [{"id": ace_id, "auto_feed": 1 if on else 0}], idle=idle, guard=guard)

    # During a print: order 6 with hass-anycubic_cloud's AnycubicPrintingSettings keys. The fan goes this way only (the
    # cloud has no fan order for an idle printer), so set_printing_fan, which the LAN sends next to set_fan, is a no-op.
    def _settings(self, **values):
        if not PRINT_SETTINGS_ENABLED:
            raise CloudError(tr(SETTINGS_OFF))
        self._account.job_order(self.conn.printer_id, SETTINGS_ORDER, {"settings": values}, owner=self._owner)
        self.conn.poll_now()
        return True

    def set_printing_temperature(self, taskid, nozzle=None, bed=None, chamber=None):
        # target_chamber_temp: Anycubic Slicer Next 2.0.0.7 sends it in the same order 6 settings (UNTESTED)
        values = {k: int(round(v)) for k, v in (("target_nozzle_temp", nozzle), ("target_hotbed_temp", bed),
                                                ("target_chamber_temp", chamber)) if v is not None}
        return bool(values) and self._settings(**values)

    def set_fan(self, pct):
        return self._via_side("set_fan", pct) if self._live_side() else self._settings(fan_speed_pct=int(pct))

    def set_printing_fan(self, taskid, pct):
        return True

    def set_print_speed_mode(self, taskid, mode):
        return self._settings(print_speed_mode=int(mode))

    # Through Rinkhals' Moonraker at the printer's LAN address while it answers (CloudConnection.side): moves, the fan
    # and the camera, which the cloud has no order for. Heating stays off there too (rinkhals.HEAT_ENABLED).
    def _live_side(self):
        side = getattr(self.conn, "side", None)
        return side if isinstance(side, rinkhals.MoonrakerPrinter) and side.connected else None

    def _via_side(self, name, *args):
        """kobra.Printer command `name` through Rinkhals; an unreachable Moonraker ends the side session now, so the
        next status shows the cloud-only controls again."""
        side = self._live_side()
        if side is None:
            raise CloudError(tr(NOT_ON_CLOUD))
        try:
            return getattr(side, name)(*args)
        except kobra.KobraError as e:
            if e.code in ("unreachable", "denied"):
                side.close()
            raise

    def move_axis(self, axis, move_type, distance=0):
        return self._via_side("move_axis", axis, move_type, distance)

    def disable_steppers(self):
        return self._via_side("disable_steppers")

    def start_camera(self):
        return None   # Rinkhals' MJPEG stream runs by itself; the cloud camera is the page's (cloud_camera.py)

    stop_camera = start_camera

    def set_light(self, on, brightness=100):
        data = {"type": LIGHT_TYPE, "status": 1 if on else 0, "brightness": int(brightness)}
        return self._account.job_order(self.conn.printer_id, LIGHT_ORDER, data, need_job=False, owner=self._owner)

    def __getattr__(self, name):
        if name.startswith("_") or not callable(getattr(kobra.Printer, name, None)):
            raise AttributeError(name)   # only kobra.Printer's commands are refused

        def refused(*args, **kwargs):
            raise CloudError(tr(NOT_ON_CLOUD))
        return refused


class CloudConnection(connection.Connection):
    """One cloud printer ("cloud:<id>") with connection.Connection's loop, listeners and backoff: the printer comes
    from the account's printer list, MQTT from the account's token (renewed once when the broker refuses it), and the
    poll is the REST printer list and job list every REST_EVERY seconds instead of MQTT queries."""

    def __init__(self, host, account, log=print, tls=tls_context, mqtt_host=MQTT_HOST, mqtt_port=MQTT_PORT):
        super().__init__(host, tls, log, mqtt_port=mqtt_port, fetch=None)
        self.account, self.printer_id, self.mqtt_host = account, printer_id(host), mqtt_host
        self._owner, self._held_stamp = account.identity, None
        self.cloud_files, self.cloud_uploads = {}, {}   # CloudPrinter._files and _uploads, across reconnects
        self._rest_at = 0.0
        self._live_box_at = 0.0    # time.monotonic() of this session's last box report over MQTT, 0 = none yet
        self._box_query_at = 0.0   # time.monotonic() from which the boxes are asked for again (BOX_INFO_ORDER)
        self._home_error = ""      # the last /v5/printer/home failure, logged once
        # the cloud's print options for this printer's model (Account.print_options): None until read; a model the
        # answer leaves out has none. _options_at: time.monotonic() before which a failed read is not tried again.
        self._cloud_options, self._options_at, self._options_error = None, 0.0, ""
        # the last printOptions/cloud raw report, replayed when Save diagnostics' raw reports are turned on later
        self._last_options_report = None
        self.camera_report = None   # the printer's last video/report, for the page's cloud camera (cloud_camera.py)
        # Rinkhals' Moonraker at the printer's LAN address (rinkhals.MoonrakerPrinter) while it answers: CloudPrinter
        # sends moves and the fan there, and the view gives its MJPEG camera. lan_for (the service sets it): () -> that
        # address, "" when none is known or OrcaSlicer does not let the plugin reach it.
        self.side, self.lan_for, self._side_at = None, None, 0.0

    def view(self):
        view = {**self.state.view(), "transport": "cloud", "upload_url": "cloud", "cloud_video": self.camera_report}
        # only the options the cloud lists for the model, never one it does not (or before it has answered)
        view["features"] = {**(view.get("features") or {}), **cloud_option_features(self._cloud_options)}
        creds = getattr(self.printer, "creds", None)   # the spool holder's material, kept as on the LAN (connection.view)
        held = self.holders.get(creds.device_id) if self.holders is not None and creds is not None else None
        if held:
            view["holder"] = held
        side = self.side
        if side is not None and side.connected:
            view.update(rinkhals_host=side.host, camera_url=rinkhals.CAMERA % rinkhals._bracket(side.host))
        return view

    @property
    def cloud_options(self):
        """The print options the cloud takes for this printer (task_settings' `supported`); none before it answered."""
        return self._cloud_options or frozenset()

    def stop(self):
        self.side = None
        super().stop()

    def retry(self):
        link = self.account.links.get((self.mqtt_host, self.mqtt_port))
        if link is not None and not self.connected:   # the user's Retry: the account session dials now too
            link.reset()
        super().retry()

    def _backoff(self, delay):
        # A parked connection must not reattempt a refused login. A different window can replace that
        # sign-in without notifying this process. Check only our local file while waiting for that change.
        while self.held and not self._retry.wait(1):
            # An in-flight request may have seen the new sign-in and rejected its stale response.
            # In that case the file stamp is current but this connection belongs to the old sign-in.
            owner = self.account.identity
            if (owner is not self._owner or self.account._stamp != self._held_stamp) and self.account.signed_in:
                self._fresh = True
                self._retry.set()
        super()._backoff(delay)

    def _side_tick(self):
        """The connection loop only (never a command's poll_now): keep the Rinkhals session at the printer's LAN
        address, polled while it answers, dropped when it stops or the address changes, looked for again at most every
        connection.LAN_RECHECK s."""
        host = self.lan_for() if self.lan_for else ""
        side = self.side
        if side is not None and side.host == host and side.connected:
            try:
                side.request("info", "query")   # an unreachable Moonraker turns `connected` off
            except Exception as e:   # an odd answer must not end the cloud session
                self.log("kobracontrol: %s: unexpected answer from Rinkhals (%s: %s)" % (self.host, type(e).__name__, e))
                side.close()
            if side.connected:
                return
        if side is not None:
            self.side = None
            self._notify()
            self.log("kobracontrol: %s: %s; moves, the fan and the camera are off over Anycubic Cloud" % (
                self.host, "Rinkhals at %s stopped answering" % side.host if side.host == host
                else "the LAN address changed from %s" % side.host))
        if not host or time.monotonic() < self._side_at:
            return
        self._side_at = time.monotonic() + connection.LAN_RECHECK
        if rinkhals.probe(host, self.rinkhals_port) is None:   # PROBE_TIMEOUT: a printer away from home costs little
            return
        side = rinkhals.MoonrakerPrinter(host, self.rinkhals_port)
        try:
            side.connect()
        except Exception:
            return
        if self._stop.is_set():
            return
        self.side = side
        self._notify()
        self.log("kobracontrol: %s: Rinkhals answers at %s; moves, the fan and the camera go through it, the rest "
                 "through Anycubic Cloud" % (self.host, host))

    def _report(self, suffix, payload):
        if isinstance(payload, dict) and payload.get("type") == "lastWill" and payload.get("action") == "onlineReport" \
                and payload.get("state") == "offline" and self.state.connected:
            # the broker's own word that the printer went away (hass-anycubic_cloud _process_mqtt_update_lastwill)
            self._went_offline(tr(OFFLINE) % (self.state.view().get("printer_name") or self.printer_id))
            return
        if suffix == "video/report" and isinstance(payload, dict):   # n: the page acts on each report once
            n = (self.camera_report or {}).get("n", 0) + 1
            self.camera_report = {"n": n, "action": str(payload.get("action") or ""), "state": str(payload.get("state") or ""),
                                  "code": _int(payload.get("code"))}
        if suffix == "multiColorBox/report" and isinstance(payload, dict) and payload.get("state") != "failed":
            data = _obj(payload.get("data"))
            if isinstance(data.get("multi_color_box"), list):
                boxes = [_clean_box(b) if isinstance(b, dict) else b for b in data["multi_color_box"]]
                payload = {**payload, "data": {**data, "multi_color_box": boxes}}
                # An empty list or a drying countdown names no slots: the REST boxes still count until some come
                if any(isinstance(b, dict) and b.get("slots") for b in boxes):
                    self._live_box_at = time.monotonic()
        super()._report(suffix, payload)

    def _open(self):
        old, self.printer, inner = self.printer, None, None
        if old:
            old.close()
        self._live_box_at = self._box_query_at = 0.0
        self.http_failed = True
        token = None
        try:
            owner = self.account.identity
            if owner is not self._owner:
                self._owner = owner
                self.cloud_files, self.cloud_uploads, self.camera_report = {}, {}, None
            self._cloud_options, self._options_at = None, 0.0   # read again for this session (Account keeps it)
            self._last_options_report = None
            entry = self.account._fresh(self.printer_id)   # may renew the session: the token is read after it
            token = self.account._data.get("token")   # the session the broker may refuse
            creds, _ = self.account.mqtt_credentials(entry)
            creds = dataclasses.replace(creds, ip=self.mqtt_host)
            profile = profiles.get(creds.mode_id)
            self.state.set_model(creds.mode_id, profile["name"] if profile else creds.model)
            self.http_failed = False
            link = cloudlink.shared(self.account, self.mqtt_host, self.mqtt_port, self.tls, self.log)
            inner = cloudlink.LinkedPrinter(creds, link, mqtt_port=self.mqtt_port, on_report=self._report,
                                            on_disconnect=self._dropped)
            inner.connect()
        except (kobra.KobraError, OSError) as e:
            if inner:
                inner.close()
            self._refused(e, token)
            return False
        if self._stop.is_set():
            inner.close()
            return False
        try:   # as connection.Connection._open: the session is never left behind
            self.printer = CloudPrinter(self, inner)
            if self._poll(initial=True) is False:
                self.printer = None
                return False   # the poll already closed it and reported why
        except BaseException:
            self.printer = None
            inner.close()
            raise
        drops = self._drops
        if self._stop.is_set() or not inner.connected:   # dropped during the first poll: the loop tries again
            self.printer = None
            inner.close()
            if not self._stop.is_set() and not self.held:
                self._fail(tr("Anycubic Cloud closed the printer's session right after it opened"), False)
            return False
        self.state.connected = True
        if self._drops != drops or not inner.connected:   # dropped on the reader thread meanwhile
            self.state.connected = False
            return False
        self._opened_at = time.monotonic()
        self.error, self.no_certificate, self.offline = "", False, False
        self.account.broker_renewed = None   # the session works: a later refusal may renew it again
        self.account._set_expired(token, False)
        self._connected.set()
        self.log("kobracontrol: connected to %s over Anycubic Cloud" % self.host)
        self._notify()
        return True

    def _refused(self, error, token):
        """Say why the session did not open: quietly for an offline printer or a network blip, once and then waiting
        for the user when only a new sign-in helps (a broker refusal renews the session once first)."""
        code = getattr(error, "code", None)
        broker = not self.http_failed   # the REST side answered: the printer is online, the broker step failed
        fresh = token is not None and token == self.account.broker_renewed   # every printer of the account: one renewal
        if broker and code in (4, 5) and not fresh:
            try:
                renewed = self.account._renew_after(token)
            except kobra.KobraError as e:   # the renewal could not reach Anycubic: retry with backoff
                self._fail(str(e), False)
                return
            if renewed:
                self.account.broker_renewed = self.account._data.get("token")
                self.log("kobracontrol: Anycubic Cloud session renewed; connecting again")
                self._fresh = True
                self._retry.set()   # at once, with the new session
                self._fail(str(error), False, offline=True)
                return
        # "denied": OrcaSlicer's audit refused the broker; a timer would only be refused again
        if code in (INVALID_TOKEN, "signed_out", "denied") or broker and code in (4, 5):
            if fresh and broker and code in (4, 5):
                self.account._set_expired(token, True)
            self._held_stamp = self.account._stamp
            self.held = True   # connection._backoff: no timer, a sign-in (service._signed_in) or Retry tries again
            ended = 0 < self.account.expires < time.time()
            why = tr(SIGN_IN_ENDED) if ended else tr(BROKER_REFUSED) % code if fresh else tr(SESSION_ENDED)
            self._fail(why if code in (4, 5) else str(error), False)
            return
        # an offline printer or the cloud out of reach is a state; the broker out of reach while the cloud says the
        # printer is online (a firewall on port 8883, say) is said
        self._fail(str(error), False, offline=code in QUIET and not broker)

    def _went_offline(self, error):
        """The printer is offline now (REST poll or the broker's onlineReport): a state; the loop reconnects quietly."""
        self._fail(error, False, offline=True)
        self._wake.set()

    def poll_now(self):
        """A status refresh after a command was sent: its failure is logged, never the command's (already sent)."""
        try:
            self._rest_at = self._box_query_at = 0.0
            self._poll(side=False)
        except Exception as e:
            self.log("kobracontrol: %s: status refresh failed: %r" % (self.host, e))

    def _auth_failed(self, error):
        printer = self.printer   # once: the loop thread may set it to None meanwhile
        if getattr(error, "code", None) not in (INVALID_TOKEN, "signed_out") or not printer:
            return False
        self._refused(error, None)
        printer.close()
        self._wake.set()
        return True

    def _poll(self, initial=False, side=True):
        """Return False when the poll ended the session, including during the first broker attachment."""
        printer = self.printer   # once: a command's poll_now runs off the loop thread, which may set it to None
        if printer and self._owner is not self.account.identity:
            self._fail(tr(NOT_SIGNED_IN), False)
            printer.close()
            self._wake.set()
            return False
        if side and not initial:   # Rinkhals: every loop poll (POLL_EVERY), on the loop thread only, never delaying a command
            self._side_tick()
        if not initial and time.monotonic() < self._rest_at:
            return
        self._rest_at = time.monotonic() + REST_EVERY
        try:
            entry = self.account._fresh(self.printer_id)
            project = self.account.active_project(self.printer_id, entry)
        except kobra.KobraError as e:
            self.log("kobracontrol: %s: Anycubic Cloud status not read (%s)" % (self.host, e))
            code = getattr(e, "code", None)
            if self._auth_failed(e):
                return False
            if code in ENDS_SESSION and printer:
                if code in QUIET:
                    self._went_offline(str(e))
                    printer.close()
                    return False
                self._fail(str(e), False)   # shown as not connected now: closing the session tells nobody
                printer.close()   # gone or signed out: the loop reconnects with its backoff
                self._wake.set()
                return False
            return
        self.state.apply("info/report", info_report(entry, project))
        self.last_seen = time.time()
        if self._poll_options() is False:
            return False
        return self._poll_boxes(initial)

    def _poll_options(self):
        """The cloud's print options for the printer's model, until read; after a failure again PRINT_OPTIONS_RETRY s
        later. A model the answer leaves out has none. Returns False when the failure ended the session."""
        if self._cloud_options is not None or time.monotonic() < self._options_at:
            return None
        model = _int(self.state.view().get("mode_id"))
        try:
            found = self.account.print_options()
        except kobra.KobraError as e:
            self._options_at = time.monotonic() + PRINT_OPTIONS_RETRY
            if str(e) != self._options_error:
                self._options_error = str(e)
                self.log("kobracontrol: %s: Anycubic Cloud print options not read (%s)" % (self.host, e))
            self._last_options_report = {"machine_type": model, "error": str(e)}
            if self.raw_reports is not None:
                self.raw_reports.note("printOptions/cloud", self._last_options_report)
            return False if self._auth_failed(e) else None
        self._options_error = ""
        self._cloud_options = found.get(str(model), frozenset()) if model is not None else frozenset()
        self._last_options_report = {"machine_type": model, "listed": str(model) in found,
                                     "options": sorted(self._cloud_options)}
        if self.raw_reports is not None:
            self.raw_reports.note("printOptions/cloud", self._last_options_report)
        self._notify()
        return None

    def replay_raw_reports(self):
        """Raw reports just turned on: the print options are read once per session, so their last answer goes in now
        rather than after the next reconnect (GitHub #235)."""
        if self.raw_reports is not None and self._last_options_report is not None:
            self.raw_reports.note("printOptions/cloud", self._last_options_report)

    def _poll_boxes(self, initial):
        """The spool holder and the ACE units: the cloud's own copy over REST until the printer reports them over MQTT,
        which it does when asked (BOX_INFO_ORDER). That copy can be old or lack an ACE, so it never replaces a live
        report. Returns False when the poll ended the session."""
        home, info = {}, {}
        try:
            home = self.account.printer_home(self.printer_id)
            self._home_error = ""
        except kobra.KobraError as e:
            if str(e) != self._home_error:
                self._home_error = str(e)
                self.log("kobracontrol: %s: Anycubic Cloud printer home not read (%s)" % (self.host, e))
            if self._auth_failed(e):
                return False
        boxes = box_report(home)
        if not boxes:
            try:
                info = self.account.printer_info(self.printer_id)
            except kobra.KobraError as e:
                self.log("kobracontrol: %s: Anycubic Cloud ACE not read (%s)" % (self.host, e))
                if self._auth_failed(e):
                    return False
            boxes = box_report(info)
        if self.raw_reports is not None and (home or info):
            self.raw_reports.note("multiColorBox/cloud", {"home": _box_fields(home), "info": _box_fields(info)})
        if boxes and self._live_box_at == 0.0:
            self.state.apply("multiColorBox/report", boxes)
        self._notify()
        hub = bool(boxes) or any(_int(d.get("has_multi_color_box")) == 1 for d in (home, info)) \
            or (profiles.get(self.state.view()["mode_id"]) or {}).get("feeder") == "head+ace"
        due = initial or self._box_query_at == 0.0 or time.monotonic() >= self._box_query_at
        if self.printer is None or not hub or not due:
            return
        self._box_query_at = time.monotonic() + BOX_QUERY_EVERY
        try:
            self.account.order(self.printer_id, BOX_INFO_ORDER, None, during_job=True, owner=self._owner)
        except kobra.KobraError as e:
            self.log("kobracontrol: %s: Anycubic Cloud ACE not asked for (%s)" % (self.host, e))
            if self._auth_failed(e):
                return False

    def _note_certificate(self, fingerprint):
        self.server_cert = None   # verified against Anycubic's CA: nothing to pin
