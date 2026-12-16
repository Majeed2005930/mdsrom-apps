
name: MDSROM Telegram Publisher

on:
  workflow_dispatch:
    inputs:
      mode:
        description: "Choose publishing mode"
        required: true
        type: choice
        default: test
        options:
          - test
          - apps

permissions:
  contents: write

jobs:
  telegram-publisher:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Run Telegram publisher
        env:
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
          TELEGRAM_MODE: ${{ inputs.mode }}
        run: python telegram_publisher.py

      - name: Save publishing state
        if: ${{ inputs.mode == 'apps' }}
        run: |
          git config user.name "MDSROM Telegram Bot"
          git config user.email "bot@mdsrom.local"
          git add telegram_state.json
          if ! git diff --staged --quiet; then
            git commit -m "Save Telegram publishing state"
            git push
          fi
