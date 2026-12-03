from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    detail = response.data
    if isinstance(detail, dict) and "detail" in detail:
        response.data = {"message": str(detail["detail"])}
    elif isinstance(detail, dict):
        response.data = {"message": "Validation failed", "errors": detail}
    else:
        response.data = {"message": str(detail)}
    return response
