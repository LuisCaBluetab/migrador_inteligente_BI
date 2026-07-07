def find_key(data, target_key):

    results = []

    def recursive_search(obj):

        if isinstance(obj, dict):

            for key, value in obj.items():

                if key == target_key:

                    results.append(value)

                recursive_search(value)

        elif isinstance(obj, list):

            for item in obj:

                recursive_search(item)

    recursive_search(data)

    return results