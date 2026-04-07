# Azure AD Authentication Setup Guide

This guide explains how to configure Azure Active Directory (Azure AD / Microsoft Entra ID) authentication for the MARS V2 application.

## Prerequisites

- An Azure subscription
- Access to Azure Active Directory (Azure AD)
- Admin permissions to create App Registrations

## Step 1: Create an App Registration in Azure Portal

1. Go to [Azure Portal](https://portal.azure.com)
2. Navigate to **Azure Active Directory** (or **Microsoft Entra ID**)
3. Click on **App registrations** in the left menu
4. Click **+ New registration**

### Registration Details:

| Field | Value |
|-------|-------|
| **Name** | `MARS Report Agents` (or your preferred name) |
| **Supported account types** | Choose based on your needs: |
| | - *Single tenant*: Only users in your organization |
| | - *Multitenant*: Users in any Azure AD directory |
| | - *Multitenant + personal*: Include Microsoft accounts |
| **Redirect URI** | Select **Single-page application (SPA)** and enter: |
| | - Development: `http://localhost:3000` |
| | - Production: `https://your-app-domain.com` |

5. Click **Register**

## Step 2: Configure the App Registration

After creating the app, you need to configure additional settings:

### 2.1 Note Your IDs

From the **Overview** page, copy these values:
- **Application (client) ID** - This is your `CLIENT_ID`
- **Directory (tenant) ID** - This is your `TENANT_ID`

### 2.2 Add Additional Redirect URIs (if needed)

1. Go to **Authentication** in the left menu
2. Under **Single-page application**, add all your redirect URIs:
   - `http://localhost:3000` (development)
   - `https://your-production-domain.com` (production)
   - Any other environments

### 2.3 Configure API Permissions

1. Go to **API permissions** in the left menu
2. Click **+ Add a permission**
3. Select **Microsoft Graph**
4. Choose **Delegated permissions**
5. Add these permissions:
   - `User.Read` (to read user profile)
6. Click **Add permissions**
7. If required, click **Grant admin consent for [Your Organization]**

### 2.4 Expose an API (for Backend Validation)

1. Go to **Expose an API** in the left menu
2. Click **+ Add a scope**
3. If prompted, set the Application ID URI (accept default or customize, e.g., `api://{client-id}`)
4. Add a scope:
   - **Scope name**: `access_as_user`
   - **Who can consent**: Admins and users
   - **Admin consent display name**: `Access MARS API`
   - **Admin consent description**: `Allows the app to access MARS API on behalf of the signed-in user`
   - **User consent display name**: `Access MARS API`
   - **User consent description**: `Allow the app to access MARS API on your behalf`
   - **State**: Enabled
5. Click **Add scope**

### 2.5 Configure Token Settings (Optional)

1. Go to **Token configuration** in the left menu
2. Click **+ Add optional claim**
3. Select **Access** token type
4. Add claims you want included:
   - `email`
   - `preferred_username`
   - `name`
5. Click **Add**

## Step 3: Configure Environment Variables

### Backend (.env)

Add these variables to your backend `.env` file:

```env
# Azure AD Authentication
AZURE_AD_TENANT_ID=your-tenant-id-here
AZURE_AD_CLIENT_ID=your-client-id-here
AZURE_AD_AUDIENCE=api://your-client-id-here

# Set to "true" to disable auth for local development (optional)
AUTH_DISABLED=false
```

### Frontend (.env.local)

Create or update `mars-frontend/.env.local`:

```env
# API URL
NEXT_PUBLIC_API_URL=http://localhost:8000/api

# Azure AD Authentication
NEXT_PUBLIC_AZURE_AD_TENANT_ID=your-tenant-id-here
NEXT_PUBLIC_AZURE_AD_CLIENT_ID=your-client-id-here
NEXT_PUBLIC_AZURE_AD_REDIRECT_URI=http://localhost:3000
```

## Step 4: Install Dependencies

### Backend

```bash
pip install PyJWT[crypto]
```

Or if using requirements.txt, it's already included.

### Frontend

```bash
cd mars-frontend
npm install @azure/msal-browser @azure/msal-react
```

Or if using package.json, dependencies are already included.

## Step 5: Test the Configuration

1. Start the backend:
   ```bash
   cd /path/to/mars-v2
   python -m uvicorn backend.main:app --reload
   ```

2. Start the frontend:
   ```bash
   cd mars-frontend
   npm run dev
   ```

3. Open http://localhost:3000 in your browser
4. You should see the login page
5. Click "Sign in with Microsoft"
6. Authenticate with your Azure AD account
7. You should be redirected to the main application

## Troubleshooting

### "AADSTS50011: The reply URL specified in the request does not match"

- Ensure your redirect URI in Azure Portal exactly matches what's in your frontend env
- Check for trailing slashes - they must match exactly
- Make sure you're using the correct platform type (SPA for this app)

### "AADSTS65001: The user or administrator has not consented"

- Go to Azure Portal > App registrations > Your app > API permissions
- Click "Grant admin consent for [Organization]"

### "Invalid token" errors on API calls

- Verify `AZURE_AD_TENANT_ID` matches in both frontend and backend
- Verify `AZURE_AD_CLIENT_ID` matches in both frontend and backend
- Check that the API scope (`api://{client-id}/access_as_user`) is correctly configured
- Ensure the token hasn't expired

### Authentication not working at all

- Check browser console for MSAL errors
- Verify all environment variables are set correctly
- Ensure you're not blocking popups (MSAL uses popup for login)

## Development Mode (Bypass Authentication)

For local development without Azure AD:

1. Set `AUTH_DISABLED=true` in backend `.env`
2. Remove or comment out Azure AD variables from frontend `.env.local`

The application will then:
- Skip token validation on the backend
- Skip login requirement on the frontend
- Use a mock "Development User" identity

## Production Deployment

For production:

1. **Never** set `AUTH_DISABLED=true`
2. Use HTTPS redirect URIs only
3. Update `NEXT_PUBLIC_AZURE_AD_REDIRECT_URI` to your production domain
4. Add the production domain to Azure Portal redirect URIs
5. Consider restricting the app to your organization only (single tenant)

## Security Notes

- Access tokens are stored in session storage (cleared when browser closes)
- Tokens are automatically refreshed before expiration
- All API calls include the Bearer token
- WebSocket connections include the token as a query parameter
- The backend validates all tokens against Azure AD's public keys
