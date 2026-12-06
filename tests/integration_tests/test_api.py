
import requests
import json
from jsonschema import validate
from jsonschema import Draft6Validator

def test_website():
    websiteurl = "https://jasonltr.com"
    websiteurl_response_code = requests.get(websiteurl)
    assert websiteurl_response_code.status_code == 200
def test_counter():
    # Visitor counter: Cloudflare Worker on the site's own domain (see worker/)
    counterapi = "https://www.jasonltr.com/api/count"
    response = requests.get(counterapi)
    assert response.status_code == 200
    assert isinstance(response.json()["count"], int)
def test_url1():
    az900cert = "https://bityl.co/Avrz"       
    az9000cert_response_code = requests.get(az900cert)
    assert az9000cert_response_code.status_code == 200
def test_url2():
    googleitcert = "https://bityl.co/AJpR"
    googleitcert_response_code = requests.get(googleitcert)
    assert googleitcert_response_code.status_code == 200
def test_url3():
    pythoncert = "https://bityl.co/AJpP"
    pythoncert_response_code = requests.get(pythoncert)
    assert pythoncert_response_code.status_code == 200