local crowdsec = require "crowdsec"
local peer = ngx.var.remote_addr

local allowed, _, lapi_error = crowdsec.allowIp(peer)
if lapi_error then
    ngx.log(ngx.ERR, "CrowdSec decision service is unavailable")
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end
if not allowed then
    return ngx.exit(ngx.HTTP_FORBIDDEN)
end

local approved, _, status, _, appsec_error = crowdsec.AppSecCheck(peer)
if appsec_error then
    ngx.log(ngx.ERR, "CrowdSec AppSec is unavailable")
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end
if not approved then
    local denial = status and status >= 400 and status < 500 and status or ngx.HTTP_FORBIDDEN
    return ngx.exit(denial)
end
