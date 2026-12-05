#include <Arduino.h>
#include <driver/gpio.h>
#include <driver/spi_master.h>
#include <esp_camera.h>
#include <esp_check.h>
#include <esp_eth.h>
#include <esp_event.h>
#include <esp_http_server.h>
#include <esp_jpg_decode.h>
#include <esp_mac.h>
#include <esp_netif.h>
#include <esp_timer.h>
#include <lwip/ip4_addr.h>
#include <lwip/sockets.h>

#include "CameraPage.h"
#include "TurquoiseMask.h"

namespace {

constexpr bool enablePreview = true;
constexpr bool highDefinitionPreview = false;
constexpr size_t frameWidth = highDefinitionPreview ? 1280 : 160;
constexpr size_t frameHeight = highDefinitionPreview ? 720 : 120;
constexpr size_t maskScale = highDefinitionPreview ? 8 : 1;
constexpr size_t maskWidth = frameWidth / maskScale;
constexpr size_t maskHeight = frameHeight / maskScale;
constexpr framesize_t frameSize = highDefinitionPreview ? FRAMESIZE_HD : FRAMESIZE_QQVGA;
constexpr jpg_scale_t jpegScale = highDefinitionPreview ? JPG_SCALE_8X : JPG_SCALE_NONE;
constexpr size_t maskPixels = maskWidth * maskHeight;
constexpr uint32_t idleCaptureIntervalMs = 150;
constexpr int cameraPowerPin = 8;
constexpr char ethernetLogTag[] = "camera-ethernet";

SemaphoreHandle_t cameraLock = nullptr;
HsvLimits hsv{155, 200, 35, 25};
uint8_t mask[(maskPixels + 7) / 8];
size_t matchingPixels = 0;
uint32_t lastCaptureMs = 0;
uint32_t frameSequence = 0;
uint32_t analysisUs = 0;
bool maskReady = false;
char cameraStatus[120] = "Waiting for the first camera frame.";
bool cameraReady = false;

bool setupCamera() {
  if (!psramFound()) {
    snprintf(cameraStatus, sizeof(cameraStatus), "PSRAM not found. Select OPI PSRAM in the board settings.");
    return false;
  }
  // DVP connector on the Waveshare ESP32-S3-ETH-CAM-KIT.
  // GPIO8 switches the camera supply. Let the rails settle before probing SCCB.
  pinMode(cameraPowerPin, OUTPUT);
  digitalWrite(cameraPowerPin, LOW);
  delay(150);
  camera_config_t camera{};
  camera.pin_pwdn = -1;
  camera.pin_reset = -1;
  camera.pin_xclk = 3;
  camera.pin_sccb_sda = 48;
  camera.pin_sccb_scl = 47;
  camera.pin_d0 = 41;
  camera.pin_d1 = 45;
  camera.pin_d2 = 46;
  camera.pin_d3 = 42;
  camera.pin_d4 = 40;
  camera.pin_d5 = 38;
  camera.pin_d6 = 15;
  camera.pin_d7 = 18;
  camera.pin_vsync = 1;
  camera.pin_href = 2;
  camera.pin_pclk = 39;
  camera.xclk_freq_hz = 20000000;
  camera.ledc_timer = LEDC_TIMER_0;
  camera.ledc_channel = LEDC_CHANNEL_0;
  camera.pixel_format = PIXFORMAT_JPEG;
  camera.frame_size = frameSize;
  camera.jpeg_quality = highDefinitionPreview ? 16 : 12;
  camera.fb_count = 2;
  camera.fb_location = CAMERA_FB_IN_PSRAM;
  camera.grab_mode = CAMERA_GRAB_LATEST;

  esp_err_t error = esp_camera_init(&camera);
  if (error == ESP_ERR_NOT_FOUND) {
    // Waveshare's Wi-Fi camera example uses a 10 MHz XCLK on the same board.
    digitalWrite(cameraPowerPin, HIGH);
    delay(50);
    digitalWrite(cameraPowerPin, LOW);
    delay(150);
    camera.xclk_freq_hz = 10000000;
    error = esp_camera_init(&camera);
  }
  if (error == ESP_OK) return true;

  snprintf(cameraStatus, sizeof(cameraStatus), "Camera initialization failed: %s (0x%x).",
           esp_err_to_name(error), unsigned(error));
  return false;
}

struct MaskDecode {
  const camera_fb_t& frame;
  bool sizeMatches;
};

size_t readJpeg(void* context, size_t index, uint8_t* buffer, size_t size) {
  const auto& frame = static_cast<MaskDecode*>(context)->frame;
  if (index >= frame.len) return 0;
  size = min(size, frame.len - index);
  if (buffer) memcpy(buffer, frame.buf + index, size);
  return size;
}

bool writeMask(void* context, uint16_t x, uint16_t y, uint16_t width, uint16_t height, uint8_t* rgb) {
  auto& decode = *static_cast<MaskDecode*>(context);
  if (!rgb) {
    if (x == 0 && y == 0) decode.sizeMatches = width == maskWidth && height == maskHeight;
    return decode.sizeMatches;
  }
  if (!decode.sizeMatches || x + width > maskWidth || y + height > maskHeight) return false;
  matchingPixels += addMaskBlock(rgb, width, height, y * maskWidth + x, maskWidth, hsv, mask);
  return true;
}

camera_fb_t* captureFrame() {
  lastCaptureMs = millis();
  maskReady = false;
  camera_fb_t* frame = esp_camera_fb_get();
  if (!frame) {
    snprintf(cameraStatus, sizeof(cameraStatus), "The camera driver returned no frame.");
    return nullptr;
  }

  const int64_t analysisStarted = esp_timer_get_time();
  MaskDecode decode{*frame, false};
  memset(mask, 0, sizeof(mask));
  matchingPixels = 0;
  if (frame->width != frameWidth || frame->height != frameHeight || frame->format != PIXFORMAT_JPEG) {
    snprintf(cameraStatus, sizeof(cameraStatus), "Unexpected camera frame: %ux%u, format=%d.",
             unsigned(frame->width), unsigned(frame->height), int(frame->format));
  } else if (esp_jpg_decode(frame->len, jpegScale, readJpeg, writeMask, &decode) != ESP_OK || !decode.sizeMatches) {
    snprintf(cameraStatus, sizeof(cameraStatus), "Cannot decode the camera JPEG (%u bytes).", unsigned(frame->len));
  } else {
    analysisUs = esp_timer_get_time() - analysisStarted;
    ++frameSequence;
    maskReady = true;
    return frame;
  }
  esp_camera_fb_return(frame);
  return nullptr;
}

bool readLimit(const char* form, const char* name, int maximum, int& value) {
  char input[4];
  if (httpd_query_key_value(form, name, input, sizeof(input)) != ESP_OK || !input[0]) return false;
  char* end = nullptr;
  const long parsed = strtol(input, &end, 10);
  if (*end || parsed < 0 || parsed > maximum || input[0] < '0' || input[0] > '9') return false;
  value = parsed;
  return true;
}

esp_err_t sendFrame(httpd_req_t* request) {
  char form[80];
  if (request->content_len == 0 || request->content_len >= sizeof(form)) {
    return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid HSV settings.");
  }
  size_t received = 0;
  while (received < request->content_len) {
    const int bytes = httpd_req_recv(request, form + received, request->content_len - received);
    if (bytes <= 0) return ESP_FAIL;
    received += bytes;
  }
  form[received] = '\0';

  HsvLimits requested{};
  if (!readLimit(form, "hMin", 359, requested.hueMin) || !readLimit(form, "hMax", 359, requested.hueMax) ||
      !readLimit(form, "sMin", 100, requested.saturationMin) || !readLimit(form, "vMin", 100, requested.valueMin) ||
      requested.hueMin > requested.hueMax) {
    return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Проверь диапазоны HSV.");
  }
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");

  xSemaphoreTake(cameraLock, portMAX_DELAY);
  hsv = requested;
  camera_fb_t* frame = cameraReady ? captureFrame() : nullptr;
  if (!frame) {
    char status[sizeof(cameraStatus)];
    memcpy(status, cameraStatus, sizeof(status));
    xSemaphoreGive(cameraLock);
    httpd_resp_set_status(request, "503 Service Unavailable");
    httpd_resp_set_type(request, "text/plain; charset=utf-8");
    return httpd_resp_sendstr(request, status);
  }
  // One response keeps the original JPEG, binary mask and count in sync.
  const int64_t capturedAt = int64_t(frame->timestamp.tv_sec) * 1000000 + frame->timestamp.tv_usec;
  const uint32_t captureAgeMs = (esp_timer_get_time() - capturedAt) / 1000;
  const struct { const char* name; size_t value; } headers[] = {
    {"X-Frame-Width", frameWidth}, {"X-Frame-Height", frameHeight},
    {"X-Mask-Width", maskWidth}, {"X-Mask-Height", maskHeight},
    {"X-JPEG-Bytes", frame->len}, {"X-Mask-Pixels", matchingPixels},
    {"X-Frame-Sequence", frameSequence}, {"X-Capture-Age-Ms", captureAgeMs}, {"X-Analysis-Us", analysisUs},
  };
  char values[sizeof(headers) / sizeof(headers[0])][12];
  for (size_t i = 0; i < sizeof(headers) / sizeof(headers[0]); ++i) {
    snprintf(values[i], sizeof(values[i]), "%u", unsigned(headers[i].value));
    httpd_resp_set_hdr(request, headers[i].name, values[i]);
  }
  httpd_resp_set_type(request, "application/octet-stream");
  esp_err_t result = httpd_resp_send_chunk(request, reinterpret_cast<const char*>(frame->buf), frame->len);
  if (result == ESP_OK) result = httpd_resp_send_chunk(request, reinterpret_cast<const char*>(mask), sizeof(mask));
  esp_camera_fb_return(frame);
  xSemaphoreGive(cameraLock);
  if (result == ESP_OK) result = httpd_resp_send_chunk(request, nullptr, 0);
  return result;
}

esp_err_t setupEthernet(esp_netif_ip_info_t& address) {
  ESP_RETURN_ON_ERROR(esp_netif_init(), ethernetLogTag, "TCP/IP initialization failed");
  const esp_err_t eventLoop = esp_event_loop_create_default();
  if (eventLoop != ESP_OK && eventLoop != ESP_ERR_INVALID_STATE) return eventLoop;
  const esp_err_t gpioInterrupts = gpio_install_isr_service(0);
  if (gpioInterrupts != ESP_OK && gpioInterrupts != ESP_ERR_INVALID_STATE) return gpioInterrupts;

  spi_bus_config_t bus{};
  bus.mosi_io_num = 11;
  bus.miso_io_num = 12;
  bus.sclk_io_num = 13;
  bus.quadwp_io_num = -1;
  bus.quadhd_io_num = -1;
  ESP_RETURN_ON_ERROR(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO), ethernetLogTag, "SPI initialization failed");

  spi_device_interface_config_t device{};
  device.command_bits = 16;
  device.address_bits = 8;
  device.clock_speed_hz = 10000000;
  device.spics_io_num = 14;
  device.queue_size = 8;
  spi_device_handle_t spi = nullptr;
  ESP_RETURN_ON_ERROR(spi_bus_add_device(SPI2_HOST, &device, &spi), ethernetLogTag, "W5500 SPI setup failed");

  eth_w5500_config_t w5500 = ETH_W5500_DEFAULT_CONFIG(spi);
  w5500.int_gpio_num = 10;
  eth_mac_config_t macConfig = ETH_MAC_DEFAULT_CONFIG();
  eth_phy_config_t phyConfig = ETH_PHY_DEFAULT_CONFIG();
  phyConfig.phy_addr = 1;
  phyConfig.reset_gpio_num = 9;
  esp_eth_mac_t* mac = esp_eth_mac_new_w5500(&w5500, &macConfig);
  esp_eth_phy_t* phy = esp_eth_phy_new_w5500(&phyConfig);
  if (!mac || !phy) return ESP_ERR_NO_MEM;

  esp_eth_handle_t driver = nullptr;
  esp_eth_config_t config = ETH_DEFAULT_CONFIG(mac, phy);
  ESP_RETURN_ON_ERROR(esp_eth_driver_install(&config, &driver), ethernetLogTag, "W5500 driver setup failed");
  uint8_t macAddress[6];
  ESP_RETURN_ON_ERROR(esp_read_mac(macAddress, ESP_MAC_ETH), ethernetLogTag, "Cannot read Ethernet MAC address");
  ESP_RETURN_ON_ERROR(esp_eth_ioctl(driver, ETH_CMD_S_MAC_ADDR, macAddress), ethernetLogTag, "Cannot set Ethernet MAC address");

  // The direct cable has no DHCP server and this link needs no default gateway.
  IP4_ADDR(&address.ip, 192, 168, 77, 2);
  IP4_ADDR(&address.netmask, 255, 255, 255, 0);
  esp_netif_inherent_config_t base = ESP_NETIF_INHERENT_DEFAULT_ETH();
  base.flags = static_cast<esp_netif_flags_t>(base.flags & ~ESP_NETIF_DHCP_CLIENT);
  base.ip_info = &address;
  esp_netif_config_t netifConfig = ESP_NETIF_DEFAULT_ETH();
  netifConfig.base = &base;
  esp_netif_t* netif = esp_netif_new(&netifConfig);
  const auto glue = esp_eth_new_netif_glue(driver);
  if (!netif || !glue) return ESP_ERR_NO_MEM;
  ESP_RETURN_ON_ERROR(esp_netif_attach(netif, glue), ethernetLogTag, "Cannot attach W5500 to TCP/IP");
  return esp_eth_start(driver);
}

void setupPreview() {
  esp_netif_ip_info_t address{};
  const esp_err_t error = setupEthernet(address);
  if (error != ESP_OK) {
    Serial.printf("Ethernet initialization failed: %s (0x%x).\n", esp_err_to_name(error), unsigned(error));
    return;
  }
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.lru_purge_enable = true;
  config.max_resp_headers = 12;
  config.recv_wait_timeout = 2;
  config.send_wait_timeout = 2;
  config.open_fn = [](httpd_handle_t, int socket) -> esp_err_t {
    const int enabled = 1;
    return setsockopt(socket, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof(enabled)) == 0 ? ESP_OK : ESP_FAIL;
  };
  httpd_handle_t server = nullptr;
  if (httpd_start(&server, &config) != ESP_OK) {
    Serial.println("Could not start the camera HTTP server.");
    return;
  }
  httpd_uri_t page{};
  page.uri = "/";
  page.method = HTTP_GET;
  page.handler = [](httpd_req_t* request) -> esp_err_t {
    httpd_resp_set_hdr(request, "Cache-Control", "no-store");
    httpd_resp_set_type(request, "text/html; charset=utf-8");
    return httpd_resp_send(request, cameraPage, sizeof(cameraPage) - 1);
  };
  httpd_uri_t frames{};
  frames.uri = "/frame";
  frames.method = HTTP_POST;
  frames.handler = sendFrame;
  if (httpd_register_uri_handler(server, &page) != ESP_OK || httpd_register_uri_handler(server, &frames) != ESP_OK) {
    httpd_stop(server);
    Serial.println("Could not register the camera HTTP handlers.");
    return;
  }
  Serial.printf("Ethernet: http://" IPSTR "/\n", IP2STR(&address.ip));
}

}  // namespace

void setup() {
  Serial.begin(115200);
  cameraLock = xSemaphoreCreateMutex();
  if (!cameraLock) {
    Serial.println("Could not create the camera mutex.");
    return;
  }
  cameraReady = setupCamera();
  if (!cameraReady) Serial.println(cameraStatus);
  if (enablePreview) setupPreview();
}

void loop() {
  static uint32_t lastReportMs = 0;
  if (!cameraLock || xSemaphoreTake(cameraLock, 0) != pdTRUE) {
    delay(1);
    return;
  }
  const uint32_t now = millis();

  if (cameraReady && now - lastCaptureMs >= idleCaptureIntervalMs) {
    if (camera_fb_t* frame = captureFrame()) esp_camera_fb_return(frame);
  }

  if (now - lastReportMs >= 1000) {
    lastReportMs = now;
    if (maskReady) {
      Serial.printf("mask=%u/%u (%.1f%%) HSV H=%d..%d S>=%d V>=%d\n", unsigned(matchingPixels),
                    unsigned(maskPixels), 100.0 * matchingPixels / maskPixels,
                    hsv.hueMin, hsv.hueMax, hsv.saturationMin, hsv.valueMin);
    } else {
      Serial.println(cameraStatus);
    }
  }
  xSemaphoreGive(cameraLock);
  delay(1);
}
