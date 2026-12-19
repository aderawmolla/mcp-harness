raise mapped_exc(message) from exc
httpx.UnsupportedProtocol: Request URL is missing an 'http://' or 'https://' protocol.

(mcp_url: "check-mcp_url")
sercvice unavailable
503


The gate passed and the app went live locally. Sim Hours then rejected mark_build_complete because release.repo_url was a filesystem path (data/work/products/larkspur-order-1/...). Their check wants an http(s) git URL, or no field at all. repo_url is optional in the contract, so a local path should never have been sent. The shift never started, and the order was marked failed.

I changed the harness so repo_url is included only when SIMHOURS_GIT_REMOTE is a real http://, https://, or git@ URL. Otherwise it is omitted.