# Use the official Nginx image based on Alpine Linux
FROM nginx:1.29-alpine

# Remove the default Nginx configuration file
RUN rm /etc/nginx/conf.d/default.conf

# Copy the custom Nginx configuration file from the build context
# The source path is relative to the build context defined in docker-compose.yml
COPY nzcvm_webapp/nzcvm_webapp_frontend/nginx.conf /etc/nginx/conf.d/default.conf

# Copy the static frontend files (HTML, CSS, JS, data)
COPY ../../index.html /usr/share/nginx/html/
COPY ../../css /usr/share/nginx/html/css
COPY ../../js /usr/share/nginx/html/js

# Cloudflare and browsers keep scripts and styles for hours. A name that changes
# with their contents makes sure that a new page gets its own.
RUN version=$(cat /usr/share/nginx/html/js/* /usr/share/nginx/html/css/* | sha256sum | cut -c1-12) \
    && sed -i "s/?v=dev\"/?v=$version\"/" /usr/share/nginx/html/index.html \
    && ! grep -q '?v=dev"' /usr/share/nginx/html/index.html

# Expose port 80 (Nginx default)
EXPOSE 80

# The base Nginx image already has a CMD to start Nginx
