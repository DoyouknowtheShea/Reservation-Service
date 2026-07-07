import os
from dotenv import load_dotenv
from datetime import datetime, timezone
from flask import Flask, request, jsonify
from pymongo import MongoClient
from collections.abc import MutableMapping
load_dotenv()

app = Flask(__name__)
PORT = int(os.getenv('RESERVATION_SERVICE', 3003))
# Database setup
MONGO_URI = os.getenv('MONGO_URI', 'mongodb://localhost:27017/')
client = MongoClient(MONGO_URI)
# Using a dedicated DB for the microservice
db = client['cs361_reservations_db']
reservations_collection = db['reservations']

# Create indexes to ensure sub-500ms query performance
reservations_collection.create_index([("resource_id", 1)])
reservations_collection.create_index([("start_time", 1)])
reservations_collection.create_index([("end_time", 1)])
# Index for our idempotency checks
reservations_collection.create_index([("idempotency_key", 1)], unique=True, sparse=True)


@app.route('/api/reservations', methods=['POST'])
def create_reservation():
    '''
    User Story 1: Create Reservation State
    '''
    data = request.get_json()

    resource_id = data.get('resourceId')
    start_str = data.get('startTime')
    end_str = data.get('endTime')
    idempotency_key = data.get('idempotencyKey')

    if not all([resource_id, start_str, end_str]):
        return jsonify({"error": "Missing required fields."}), 400

    try:
        # standardizing string parsing to enforce UTC
        start_time = datetime.fromisoformat(start_str.replace('Z', '+00:00'))
        end_time = datetime.fromisoformat(end_str.replace('Z', '+00:00'))
    except ValueError:
        return jsonify({"error": "Invalid date format. Must be ISO 8601."}), 400

    # Data Integrity Check
    now = datetime.now(timezone.utc)
    if start_time < now:
        return jsonify({"error": "startTime cannot be in the past."}), 400
    if end_time <= start_time:
        return jsonify({"error": "endTime must be greater than startTime."}), 400

    # Check and catch the duplicate idempotency_key and return the existing successful result.
    if idempotency_key:
        existing_res = reservations_collection.find_one({"idempotency_key": idempotency_key})
        if existing_res:
            return jsonify({
                "message": "Duplicate request gracefully ignored.",
                "reservationId": str(existing_res["_id"]),
                "status": existing_res["status"]
            }), 201

    # Overlap Check: Prevent overlapping reservations for the same resource
        overlap = reservations_collection.find_one({
        "resource_id": resource_id,
        "status": "ACTIVE",
        "start_time": {"$lt": end_time},
        "end_time": {"$gt": start_time}
    })

    if overlap:
        return jsonify({"error": "The item is already reserved during this time block."}), 409

    # Write to database with ACTIVE status
    record = {
        "resource_id": resource_id,
        "start_time": start_time,
        "end_time": end_time,
        "status": "ACTIVE",
        "idempotency_key": idempotency_key
    }

    try:
        result = reservations_collection.insert_one(record)
        return jsonify({
            "message": "Reservation created.",
            "reservationId": str(result.inserted_id)
        }), 201
    except Exception as e:
        return jsonify({"error": f"Database failure: {str(e)}"}), 500


@app.route('/api/reservations/<resource_id>', methods=['GET'])
def get_reservations(resource_id):
    '''
    User Story 2: Deadline Retrieval
    Query Params: queryStartDate, queryEndDate
    '''
    start_str = request.args.get('queryStartDate')
    end_str = request.args.get('queryEndDate')

    if not start_str or not end_str:
        return jsonify({"error": "Must provide queryStartDate and queryEndDate"}), 400

    try:
        query_start = datetime.fromisoformat(start_str.replace('Z', '+00:00'))
        query_end = datetime.fromisoformat(end_str.replace('Z', '+00:00'))
    except ValueError:
        return jsonify({"error": "Invalid date format. Must be ISO 8601."}), 400

    # Find reservations that occur wholely or partially within the query window
    cursor = reservations_collection.find({
        "resource_id": resource_id,
        "status": "ACTIVE",
        "start_time": {"$lt": query_end},
        "end_time": {"$gt": query_start}
    })

    reservations = []
    for res in cursor:
        reservations.append({
            "reservationId": str(res["_id"]),
            "resourceId": res["resource_id"],
            # Return standard ISO 8601 strings
            "startTime": res["start_time"].isoformat(),
            "endTime": res["end_time"].isoformat(),
            "status": res["status"]
        })

    # Returns an empty array [] if nothing is found
    return jsonify(reservations), 200


if __name__ == '__main__':
    app.run(port=PORT, debug=True)