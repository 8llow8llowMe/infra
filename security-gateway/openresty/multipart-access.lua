local presign_parameters = {
    partNumber = true,
    uploadId = true,
    ["X-Amz-Algorithm"] = true,
    ["X-Amz-Credential"] = true,
    ["X-Amz-Date"] = true,
    ["X-Amz-Expires"] = true,
    ["X-Amz-SignedHeaders"] = true,
    ["X-Amz-Signature"] = true,
    ["x-id"] = true,
}

local method = ngx.req.get_method()
if method ~= "PUT" and method ~= "OPTIONS" then return ngx.exit(405) end

local origin = ngx.var.http_origin
if origin and ngx.var.multipart_allowed_origin == "" then return ngx.exit(403) end

local allowed, _, decision_error = require("crowdsec").allowIp(ngx.var.remote_addr)
if decision_error then return ngx.exit(503) end
if not allowed then return ngx.exit(403) end

if method == "OPTIONS" then
    if not origin or ngx.var.http_access_control_request_method ~= "PUT" then
        return ngx.exit(403)
    end
    return ngx.exit(204)
end

if not ngx.var.http_content_length or ngx.var.http_transfer_encoding then return ngx.exit(411) end
local length = tonumber(ngx.var.http_content_length)
if not length or length < 1 then return ngx.exit(400) end
if length > 33554432 then return ngx.exit(413) end

local args, err = ngx.req.get_uri_args(10)
if err then return ngx.exit(400) end
for key, value in pairs(args) do
    if not presign_parameters[key] or type(value) ~= "string" or value == "" then
        return ngx.exit(400)
    end
end
local part = tonumber(args.partNumber)
if not part or part % 1 ~= 0 or part < 1 or part > 10000 or not args.uploadId then
    return ngx.exit(400)
end
if args["X-Amz-Algorithm"] ~= "AWS4-HMAC-SHA256" or not args["X-Amz-Signature"] then
    return ngx.exit(403)
end
