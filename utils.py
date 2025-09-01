import requests

def get_server_ip():
    """
    Retrieves the public IP address of the server using an external service.

    Returns:
        str: The public IP address as a string, or an error message if it fails.
    """
    try:
        response = requests.get('https://api.ipify.org?format=json', timeout=10)
        response.raise_for_status()
        ip_address = response.json()['ip']
        return ip_address
    except requests.exceptions.RequestException as e:
        print(f"ERROR: Could not get public IP address: {e}")
        return "Could not retrieve IP address."
    except Exception as e:
        print(f"ERROR: An unexpected error occurred while getting public IP: {e}")
        return "An unexpected error occurred."