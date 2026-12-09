import sys, urllib.request, urllib.parse
case = sys.argv[1] if len(sys.argv) > 1 else ""
url = "https://docs.payment-standards.org/rules/current.md?context=" + urllib.parse.quote(case)
print(urllib.request.urlopen(url, timeout=10).read().decode())
