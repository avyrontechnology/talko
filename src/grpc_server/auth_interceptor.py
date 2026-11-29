import grpc


class ApiKeyServerInterceptor(grpc.aio.ServerInterceptor):
    """Rejects any call whose ``x-api-key`` metadata doesn't match the
    configured shared service-to-service key (TALKO_GRPC_API_KEY).

    This is transport-level trust ("is the caller a service we trust at
    all"), separate from each RPC's own talko_api_key field, which
    identifies WHICH partner is calling.
    """

    def __init__(self, valid_key: str):
        self._valid_key = valid_key

        async def deny(_request, context):
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "Invalid API key")

        self._deny_handler = grpc.unary_unary_rpc_method_handler(deny)

    async def intercept_service(self, continuation, handler_call_details):
        metadata = dict(handler_call_details.invocation_metadata or [])
        if metadata.get("x-api-key") != self._valid_key:
            return self._deny_handler
        return await continuation(handler_call_details)
