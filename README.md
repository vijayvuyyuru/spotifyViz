# Module spotify-viz 

This module fetches the current image from the spotify account and updates an led box based on that.

## Model vijayapt:spotify-viz:spotify-viz

Provide a description of the model and any relevant information.

### Configuration
The following attribute template can be used to configure this model:

```json
{
"interval": <float>,
"cache_path": <string>,
"led_module": <string>,
"client_id": <string>,
"client_secret": <string>,
"redirect_uri": <string>
}
```

#### Attributes

The following attributes are available for this model:

| Name          | Type   | Inclusion | Description                |
|---------------|--------|-----------|----------------------------|
| `attribute_1` | float  | Required  | Description of attribute 1 |
| `attribute_2` | string | Optional  | Description of attribute 2 |

#### Example Configuration

```json
{
  "attribute_1": 1.0,
  "attribute_2": "foo"
}
```
