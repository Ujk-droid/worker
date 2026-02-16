# Approval Dashboard

The Approval Dashboard is a premium UI component that provides a sleek, modern interface for managing pending actions that require human approval.

## Features

- **Grid Layout**: Displays pending actions in a responsive grid of cards
- **Platform Icons**: Shows relevant icons based on the platform (Gmail, LinkedIn, Twitter, etc.)
- **Image Previews**: Renders images found in the markdown content
- **Text Previews**: Scrollable previews of the content with limited height
- **Glassmorphism Buttons**: Stylish "Approve & Execute" button with glass effect
- **Loading States**: Spinner animation during processing
- **Reject Option**: Moves files to Trash directory instead of approving
- **Dark Theme**: Sleek dark theme with cyan/emerald accents

## Components

### ApprovalCard
Individual card component that displays:
- Platform icon
- Image preview (if available)
- Text content preview
- Action buttons

### ApprovalDashboard
Main dashboard component that:
- Fetches pending files from the API
- Maps files to ApprovalCard components
- Handles approve/reject actions
- Manages loading and error states

## API Endpoints Used

- `GET /api/approve` - Fetches all pending files
- `POST /api/approve` - Approves or rejects a file
  - Body: `{ filename: string, action: 'approve'|'reject' }`

## Styling

- Background: `slate-900`
- Card background: `slate-800` with `slate-700` borders
- Primary buttons: Gradient from `cyan-600` to `emerald-600` with glassmorphism effect
- Secondary buttons: `rose-500` variants
- Glassmorphism effect achieved with `backdrop-blur-sm` class

## Usage

The dashboard is accessible at `/dashboard/approval` and automatically fetches pending files on load. Users can approve or reject each item individually.

## Dependencies

- `next/image` - For optimized image rendering
- `lucide-react` - For platform and action icons
- `Tailwind CSS` - For styling