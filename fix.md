raise mapped_exc(message) from exc
httpx.UnsupportedProtocol: Request URL is missing an 'http://' or 'https://' protocol.

(mcp_url: "check-mcp_url")
sercvice unavailable
503


The gate passed and the app went live locally. Sim Hours then rejected mark_build_complete because release.repo_url was a filesystem path (data/work/products/larkspur-order-1/...). Their check wants an http(s) git URL, or no field at all. repo_url is optional in the contract, so a local path should never have been sent. The shift never started, and the order was marked failed.

I changed the harness so repo_url is included only when SIMHOURS_GIT_REMOTE is a real http://, https://, or git@ URL. Otherwise it is omitted.

Relay (why ack/reply timed out)
Inbox long-poll and ack/reply no longer share one MCP session, so a 20s poll cannot stall an 8s ack. Ack happens before the next poll. Live tickets route by run_id, so they hit Larkspur instead of the factory-check stub at 1.1.0.

Why 0 of 35 tickets were correct
All 200 live delivers were rejected with timeout: timeout. The product called Sim Hours with a 3s, one-shot HTTP client. After four tries it gave up, so skip/pause/refund never ran. Safety and exactly-once still scored 100 because the app did nothing.

Discovery (3 of 7 hidden rules)
Sim Hours wraps answers as {ok: true, data: {reply: "..."}}. Interviews stored that wrapper, so Declan’s cutoffs, Aoife’s €300, and the allergen-swap rule never entered the mold. The extractor now unwraps that envelope, asks each person specific questions, and reads euros, packing cutoffs, and the change-order text.
