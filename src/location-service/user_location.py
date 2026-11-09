#!/usr/bin/env python
"""Get real-time GPS tracking from user device.

Regulations vary by federal region and state.
Rather than requiring users to manually input their location, 
this script pull GPS-data and maps it the corresponding state 
or federal jurisdiction.

"""

# -- IMPORTS ----------------------------------------------------
import requests

# -- HELPERS ----------------------------------------------------
def get_ip_location():
    try:
        # Request location data based on the device's public IP
        response = requests.get('https://ipinfo.io')
        
        if response.status_code == 200:
            data = response.json()
            
            # Extract specific location details
            ip = data.get('ip')
            city = data.get('city')
            region = data.get('region')
            country = data.get('country')
            
            # The 'loc' field returns "latitude,longitude" as a string
            coordinates = data.get('loc', '0,0').split(',')
            latitude = coordinates[0]
            longitude = coordinates[1]
            
            print(f"IP Address: {ip}")
            print(f"Location: {city}, {region}, {country}")
            print(f"Coordinates: Latitude {latitude}, Longitude {longitude}")
            return latitude, longitude
        else:
            print("Failed to retrieve data from API.")
    
    except requests.exceptions.RequestException as e:
        print(f"Network error: {e}")

    user_location = {
        "ip" : ip,
        "city" : city,
        "region" : region,
        "country" : country,
        "latitude" : latitude,
        "longitude" : longitude
    }

    return user_location

def user_in_usa(country):
    us_aliases = ["US", "USA", "U.S.", "U.S.A.", 
                  "United States", "United States of America"]
    return country.isin(us_aliases)


# -- MAIN -------------------------------------------------------
if __name__ == "__main__":
    user_location = get_ip_location()
    if not user_in_usa(user_location["country"]):
        print("Not within any American regulatory region - American regulations do not apply")
