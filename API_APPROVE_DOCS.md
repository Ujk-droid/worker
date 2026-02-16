# Approve API Endpoint Documentation

## Overview
The `/api/approve` endpoint serves as a bridge to the backend file system, allowing management of files in the `Pending_Approval/` directory.

## Endpoints

### GET /api/approve
Lists all `.md` files in the `Pending_Approval/` directory along with their content and associated image paths.

#### Response
```json
{
  "files": [
    {
      "fileName": "string",
      "content": "string",
      "imagePaths": ["string"]
    }
  ]
}
```

### POST /api/approve
Approves a specific file by:
1. Reading the file from `Pending_Approval/`
2. Marking all unchecked checkboxes `[ ]` as checked `[x]`
3. Moving the file to the `Approved/` directory

#### Request Body
```json
{
  "filename": "string"  // Required: Name of the file to approve
}
```

#### Response
```json
{
  "message": "string"  // Success message
}
```

## Error Handling
- `400 Bad Request`: When filename is missing in POST request
- `404 Not Found`: When specified file doesn't exist in Pending_Approval
- `500 Internal Server Error`: When file operations fail

## Dependencies
- `fs-extra`: For safe file operations
- `path`: For path manipulation

## Directory Structure Assumption
- Files awaiting approval: `../Pending_Approval/`
- Approved files destination: `../Approved/`