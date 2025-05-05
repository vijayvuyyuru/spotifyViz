from io import BytesIO
import requests
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from PIL import Image
import matplotlib.pyplot as plt
import numpy as np
import colorsys
import asyncio
import random

from viam.robot.client import RobotClient
from viam.rpc.dial import Credentials, DialOptions
from viam.components.generic import Generic


def color_distance(color1, color2):
    # Convert RGB to HSV for better color distance calculation
    hsv1 = colorsys.rgb_to_hsv(color1[0]/255, color1[1]/255, color1[2]/255)
    hsv2 = colorsys.rgb_to_hsv(color2[0]/255, color2[1]/255, color2[2]/255)
    
    # Calculate weighted distance in HSV space
    h_diff = min(abs(hsv1[0] - hsv2[0]), 1 - abs(hsv1[0] - hsv2[0])) * 2
    s_diff = abs(hsv1[1] - hsv2[1])
    v_diff = abs(hsv1[2] - hsv2[2])
    
    # Weight hue more heavily than saturation and value
    return h_diff * 0.6 + s_diff * 0.2 + v_diff * 0.2


def get_dominant_colors(pil_img: Image.Image, palette_size=32, num_colors=3, min_distance=0.2):
    # Resize image to speed up processing
    img = pil_img.copy()
    img.thumbnail((100, 100))

    # Reduce colors (uses k-means internally)
    paletted = img.convert('P', palette=Image.ADAPTIVE, colors=palette_size)

    # Find the color that occurs most often
    palette = paletted.getpalette()
    color_counts = sorted(paletted.getcolors(), reverse=True)

    dominant_colors = []
    for count, palette_index in color_counts:
        color = palette[palette_index*3:palette_index*3+3]
        
        # Check if this color is sufficiently different from already selected colors
        if not dominant_colors or all(color_distance(color, existing_color) > min_distance 
                                    for existing_color in dominant_colors):
            dominant_colors.append(color)
            if len(dominant_colors) == num_colors:
                break

    return dominant_colors


def visualize_colors(colors, title, image):
    # Create a figure with two subplots
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6))
    
    # Plot the album image
    ax1.imshow(image)
    ax1.axis('off')
    ax1.set_title('Album Artwork')
    
    # Plot the dominant colors
    color_array = np.array(colors) / 255.0  # Normalize colors to [0,1] range
    ax2.imshow([color_array])
    ax2.set_title(f'Dominant Colors ({title})')
    ax2.axis('off')
    
    # Add color values as text
    for i, color in enumerate(colors):
        ax2.text(i, 0.5, f'RGB: {color}', 
                ha='center', va='center', 
                color='white' if sum(color) < 384 else 'black')
    
    plt.tight_layout()
    # Don't call plt.show() here
    return fig

def enhance_colors(colors, saturation_factor=2.0, value_factor=1.5):
    enhanced_colors = []
    for color in colors:
        # Convert RGB to HSV
        r, g, b = [x/255.0 for x in color]
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        
        # Increase saturation and value
        s = min(1.0, s * saturation_factor)
        v = min(1.0, v * value_factor)
        
        # Convert back to RGB
        r, g, b = colorsys.hsv_to_rgb(h, s, v)
        enhanced_color = [int(x * 255) for x in [r, g, b]]
        enhanced_colors.append(enhanced_color)
    
    return enhanced_colors

async def connect():
    opts = RobotClient.Options.with_api_key( 
        api_key='w322e2w3c8kb21le72mjk218k25yf1cp',
        api_key_id='5d5e96a3-e340-4035-b04d-f005a88b20bd'
    )
    return await RobotClient.at_address('lightbox-main.r10a9797f7.viam.cloud', opts)

async def main():
    machine = await connect()
    plt.ion()  # Turn on interactive mode
    
    while True:
        try:
            sp = spotipy.Spotify(auth_manager=SpotifyOAuth(scope=["user-read-currently-playing"], 
                                                        client_id="8639cea3e40d4ff2977bf4234b3f202c", 
                                                        client_secret="829de5e1e50e4f6fab3218edfe8c3917",
                                                        redirect_uri="https://example.com"))

            results = sp.current_playback(market="US")
            
            if results is None:
                print("No track currently playing")
                await asyncio.sleep(5)
                continue

            # Get the middle-sized album image URL (300x300)
            album_image_url = results['item']['album']['images'][1]['url']
            print(f"Album Image URL: {album_image_url}")

            # Download the image
            response = requests.get(album_image_url)
            image = Image.open(BytesIO(response.content))

            # Get and visualize colors with different palette sizes
            dominant_colors = get_dominant_colors(image)
            print(f"\nOriginal Colors: {dominant_colors}")
            
            # Enhance the colors
            enhanced_colors = enhance_colors(dominant_colors)
            print(f"Enhanced Colors: {enhanced_colors}")
            
            # If we have fewer than 3 colors, fill with the most common color
            if len(enhanced_colors) < 3:
                most_common_color = enhanced_colors[0]  # First color is the most common
                while len(enhanced_colors) < 3:
                    enhanced_colors.append(most_common_color)
                print(f"Filled with most common color - Final colors: {enhanced_colors}")

            led = Generic.from_robot(machine, "multi-led")
            
            # Create command dictionary for each LED
            led_commands = {}
            for i, color in enumerate(enhanced_colors):
                # Randomly choose between pulse and comet
                if i == 0:
                    animation_type = random.choice(["pulse", "comet", "comet"])
                else:
                    animation_type = "pulse"
                
                command = {
                    "set_animation": animation_type,
                    "color": color
                }
                
                # Set speed based on animation type
                if animation_type == "pulse":
                    command["speed"] = 0.001
                    command["period"] = random.randint(2, 15)
                else:  # comet
                    command["speed"] = random.uniform(0.001, 0.1)
                    command["tail_length"] = random.randint(70, 144)
                
                led_commands[str(i)] = command
            
            await led.do_command(led_commands)
            
            # Create and display the visualization
            fig = visualize_colors(enhanced_colors, f"Enhanced Colors", image)
            fig.canvas.draw()
            fig.canvas.flush_events()
            
            # Wait for 5 seconds before next iteration
            await asyncio.sleep(5)
            
        except Exception as e:
            print(f"Error occurred: {e}")
            await asyncio.sleep(5)  # Still wait 5 seconds even if there's an error
            continue

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nProgram stopped by user")
        plt.close('all')  # Close all figures when stopping




